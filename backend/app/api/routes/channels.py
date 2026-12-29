"""Каналы: список и детали."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_owner
from app.db.session import get_session
from app.domain.models import Channel, ImportedMessage, User
from app.schemas.telegram import ChannelOut, ChannelUpdate
from app.services.primary_channel import primary_channel

router = APIRouter(prefix="/channels", tags=["channels"])


@router.get("", response_model=list[ChannelOut], summary="Список каналов")
async def list_channels(session: AsyncSession = Depends(get_session)) -> list[Channel]:
    """Все импортированные каналы."""
    result = await session.execute(select(Channel).order_by(Channel.created_at))
    return list(result.scalars().all())


@router.get("/primary", response_model=ChannelOut | None, summary="Основной канал редакции")
async def get_primary_channel(session: AsyncSession = Depends(get_session)) -> Channel | None:
    return await primary_channel(session)


@router.get("/{channel_id}", response_model=ChannelOut, summary="Канал")
async def get_channel(
    channel_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> Channel:
    """Один канал по внутреннему UUID."""
    channel = await session.scalar(select(Channel).where(Channel.id == channel_id))
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Канал не найден")
    return channel


@router.put("/{channel_id}", response_model=ChannelOut, summary="Настройки канала (OWNER)")
async def update_channel(
    channel_id: uuid.UUID,
    payload: ChannelUpdate,
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> Channel:
    """Подпись автора, добавляемая к постам канала."""
    channel = await session.scalar(select(Channel).where(Channel.id == channel_id))
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Канал не найден")
    if "signature" in payload.model_fields_set:
        channel.signature = (payload.signature or "").strip() or None
        await session.commit()
        await session.refresh(channel)
    return channel


@router.get("/{channel_id}/stats", summary="Статистика канала")
async def channel_stats(
    channel_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> dict:
    """Фактическая статистика импортированных сообщений канала.

    Только арифметика по данным из БД — без классификации и оценок (§5.5).
    """
    channel = await session.scalar(select(Channel).where(Channel.id == channel_id))
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Канал не найден")

    from sqlalchemy import func

    total = await session.scalar(
        select(func.count())
        .select_from(ImportedMessage)
        .where(ImportedMessage.channel_id == channel_id)
    )
    by_type_rows = await session.execute(
        select(ImportedMessage.message_type, func.count())
        .where(ImportedMessage.channel_id == channel_id)
        .group_by(ImportedMessage.message_type)
    )
    date_min = await session.scalar(
        select(func.min(ImportedMessage.date)).where(ImportedMessage.channel_id == channel_id)
    )
    date_max = await session.scalar(
        select(func.max(ImportedMessage.date)).where(ImportedMessage.channel_id == channel_id)
    )
    with_media = await session.scalar(
        select(func.count())
        .select_from(ImportedMessage)
        .where(ImportedMessage.channel_id == channel_id, ImportedMessage.has_media.is_(True))
    )

    return {
        "channel_id": str(channel_id),
        "telegram_id": channel.telegram_id,
        "username": channel.username,
        "title": channel.title,
        "total_messages": int(total or 0),
        "by_type": {k: int(v) for k, v in by_type_rows.all()},
        "date_first": date_min.isoformat() if date_min else None,
        "date_last": date_max.isoformat() if date_max else None,
        "with_media": int(with_media or 0),
    }
