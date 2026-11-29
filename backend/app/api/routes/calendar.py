"""Контент-календарь: публикации по запланированному времени."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.posts import _build_out
from app.db.session import get_session
from app.domain.models import Post
from app.schemas.posts import PostOut
from app.services.posts import PostService

router = APIRouter(prefix="/calendar", tags=["calendar"])


def _parse(value: str | None, field: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{field}: ожидается ISO-дата") from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


@router.get("", response_model=list[PostOut], summary="Календарь публикаций")
async def get_calendar(
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
) -> list[PostOut]:
    start = _parse(date_from, "date_from")
    end = _parse(date_to, "date_to")

    stmt = select(Post).where(Post.scheduled_at.is_not(None))
    if start is not None:
        stmt = stmt.where(Post.scheduled_at >= start)
    if end is not None:
        stmt = stmt.where(Post.scheduled_at <= end)
    if status_filter:
        stmt = stmt.where(Post.status == status_filter)
    stmt = stmt.order_by(Post.scheduled_at)

    posts = list((await session.execute(stmt)).scalars().all())
    service = PostService(session)
    return [await _build_out(session, service, post) for post in posts]
