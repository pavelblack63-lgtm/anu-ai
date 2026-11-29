"""Просмотр истории импортированных сообщений."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import ImportedMessage
from app.schemas.telegram import MessageOut, MessagePage, PageMeta

router = APIRouter(prefix="/messages", tags=["messages"])


def _parse_query_dt(value: str | None, field: str) -> datetime | None:
    """Разбирает ISO-дату из query-параметра. Некорректное значение → 422."""
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,  # литерал: HTTP_422_UNPROCESSABLE_ENTITY устарел
            detail=f"Параметр {field} должен быть ISO-датой: {value!r}",
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


@router.get("", response_model=MessagePage, summary="История сообщений")
async def list_messages(
    channel_id: uuid.UUID | None = Query(default=None, description="Фильтр по каналу"),
    search: str | None = Query(default=None, min_length=1, description="Поиск по тексту"),
    message_type: str | None = Query(default=None, description="message | service"),
    date_from: str | None = Query(default=None, description="ISO-дата начала периода"),
    date_to: str | None = Query(default=None, description="ISO-дата конца периода"),
    limit: int = Query(default=None, ge=1, description="Размер страницы"),
    offset: int = Query(default=0, ge=0, description="Смещение"),
    session: AsyncSession = Depends(get_session),
) -> MessagePage:
    """Постраничный список сообщений с фильтрами.

    Реализует «просмотр истории в Web Dashboard» (§22, шаг 7).
    """
    settings = get_settings()
    page_size = min(limit or settings.page_size_default, settings.page_size_max)

    date_from_dt = _parse_query_dt(date_from, "date_from")
    date_to_dt = _parse_query_dt(date_to, "date_to")

    stmt = select(ImportedMessage)
    count_stmt = select(func.count()).select_from(ImportedMessage)

    if channel_id is not None:
        stmt = stmt.where(ImportedMessage.channel_id == channel_id)
        count_stmt = count_stmt.where(ImportedMessage.channel_id == channel_id)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(ImportedMessage.text.ilike(pattern))
        count_stmt = count_stmt.where(ImportedMessage.text.ilike(pattern))
    if message_type:
        stmt = stmt.where(ImportedMessage.message_type == message_type)
        count_stmt = count_stmt.where(ImportedMessage.message_type == message_type)
    if date_from_dt is not None:
        stmt = stmt.where(ImportedMessage.date >= date_from_dt)
        count_stmt = count_stmt.where(ImportedMessage.date >= date_from_dt)
    if date_to_dt is not None:
        stmt = stmt.where(ImportedMessage.date <= date_to_dt)
        count_stmt = count_stmt.where(ImportedMessage.date <= date_to_dt)

    total = int((await session.execute(count_stmt)).scalar_one())

    rows = await session.execute(
        stmt.order_by(ImportedMessage.date.desc()).limit(page_size).offset(offset)
    )
    items = [MessageOut.model_validate(m) for m in rows.scalars().all()]

    return MessagePage(
        items=items,
        meta=PageMeta(
            total=total,
            limit=page_size,
            offset=offset,
            has_more=offset + len(items) < total,
        ),
    )


@router.get("/{message_id}", response_model=MessageOut, summary="Сообщение")
async def get_message(
    message_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    """Одно сообщение по внутреннему UUID."""
    msg = await session.scalar(select(ImportedMessage).where(ImportedMessage.id == message_id))
    if msg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Сообщение не найдено")
    return MessageOut.model_validate(msg)


@router.get("/{message_id}/raw", summary="Оригинал записи")
async def get_message_raw(
    message_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> dict:
    """Оригинальная запись из `result.json` (поле `raw`) без потерь.

    Позволяет восстановить entities/сегменты Telegram при необходимости.
    """
    msg = await session.scalar(select(ImportedMessage).where(ImportedMessage.id == message_id))
    if msg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Сообщение не найдено")
    if not msg.raw:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Оригинал не сохранён")
    return dict(msg.raw)
