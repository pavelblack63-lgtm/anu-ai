"""Контент-план и пропорции рубрик (§6.2)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.domain.models import AudienceSegment, Channel, ContentPlanItem, Post, Rubric
from app.schemas.content_plan import (
    ContentPlanItemCreate,
    ContentPlanItemOut,
    ContentPlanItemUpdate,
    ContentPlanProportionsOut,
    RubricShareRow,
)

router = APIRouter(prefix="/content-plan", tags=["content-plan"])


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _share(count: int, total: int) -> float:
    return round(count * 100 / total, 1) if total else 0.0


async def _get_item(session: AsyncSession, item_id: uuid.UUID) -> ContentPlanItem:
    item = await session.get(ContentPlanItem, item_id)
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Пункт контент-плана не найден"
        )
    return item


@router.get("", response_model=list[ContentPlanItemOut], summary="Контент-план")
async def list_plan(
    channel_id: uuid.UUID | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[ContentPlanItemOut]:
    stmt = select(ContentPlanItem)
    if channel_id is not None:
        stmt = stmt.where(ContentPlanItem.channel_id == channel_id)
    if date_from is not None:
        stmt = stmt.where(ContentPlanItem.planned_date >= _utc(date_from))
    if date_to is not None:
        stmt = stmt.where(ContentPlanItem.planned_date <= _utc(date_to))
    if status_filter:
        stmt = stmt.where(ContentPlanItem.status == status_filter)
    stmt = (
        stmt.order_by(ContentPlanItem.planned_date, ContentPlanItem.created_at)
        .limit(limit)
        .offset(offset)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [ContentPlanItemOut.model_validate(row) for row in rows]


@router.post(
    "",
    response_model=ContentPlanItemOut,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить пункт контент-плана",
)
async def create_item(
    payload: ContentPlanItemCreate,
    session: AsyncSession = Depends(get_session),
) -> ContentPlanItemOut:
    if await session.get(Channel, payload.channel_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Канал не найден")
    if payload.rubric_id is not None and await session.get(Rubric, payload.rubric_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Рубрика не найдена")
    if (
        payload.segment_id is not None
        and await session.get(AudienceSegment, payload.segment_id) is None
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Сегмент не найден")
    item = ContentPlanItem(
        channel_id=payload.channel_id,
        planned_date=_utc(payload.planned_date),
        title=payload.title.strip(),
        description=payload.description,
        rubric_id=payload.rubric_id,
        segment_id=payload.segment_id,
        status="planned",
        notes=payload.notes,
    )
    session.add(item)
    await session.commit()
    await session.refresh(item)
    return ContentPlanItemOut.model_validate(item)


@router.get(
    "/proportions",
    response_model=ContentPlanProportionsOut,
    summary="Пропорции рубрик: цель / план / факт",
)
async def plan_proportions(
    channel_id: uuid.UUID = Query(...),
    days: int = Query(default=30, ge=1, le=365),
    session: AsyncSession = Depends(get_session),
) -> ContentPlanProportionsOut:
    now = datetime.now(UTC)
    horizon = now + timedelta(days=days)
    since = now - timedelta(days=days)

    planned_rows = (
        await session.execute(
            select(ContentPlanItem.rubric_id, func.count())
            .where(
                ContentPlanItem.channel_id == channel_id,
                ContentPlanItem.status.in_(("planned", "in_progress")),
                ContentPlanItem.planned_date >= now,
                ContentPlanItem.planned_date <= horizon,
            )
            .group_by(ContentPlanItem.rubric_id)
        )
    ).all()
    published_rows = (
        await session.execute(
            select(Post.rubric_id, func.count())
            .where(
                Post.channel_id == channel_id,
                Post.status == "PUBLISHED",
                Post.updated_at >= since,
            )
            .group_by(Post.rubric_id)
        )
    ).all()

    planned = {rubric_id: int(count) for rubric_id, count in planned_rows}
    published = {rubric_id: int(count) for rubric_id, count in published_rows}
    planned_total = sum(planned.values())
    published_total = sum(published.values())

    rubrics = (await session.execute(select(Rubric).order_by(Rubric.name))).scalars().all()
    rows: list[RubricShareRow] = []
    for rubric in rubrics:
        p_count = planned.get(rubric.id, 0)
        f_count = published.get(rubric.id, 0)
        rows.append(
            RubricShareRow(
                rubric_id=rubric.id,
                name=rubric.name,
                target_percent=(
                    float(rubric.content_share_percent)
                    if rubric.content_share_percent is not None
                    else None
                ),
                planned=p_count,
                planned_percent=_share(p_count, planned_total),
                published=f_count,
                published_percent=_share(f_count, published_total),
            )
        )

    extra_planned = planned.get(None, 0)
    extra_published = published.get(None, 0)
    if extra_planned or extra_published:
        rows.append(
            RubricShareRow(
                rubric_id=None,
                name="Без рубрики",
                target_percent=None,
                planned=extra_planned,
                planned_percent=_share(extra_planned, planned_total),
                published=extra_published,
                published_percent=_share(extra_published, published_total),
            )
        )

    return ContentPlanProportionsOut(
        channel_id=channel_id,
        days=days,
        planned_total=planned_total,
        published_total=published_total,
        rows=rows,
    )


@router.patch("/{item_id}", response_model=ContentPlanItemOut, summary="Обновить пункт плана")
async def update_item(
    item_id: uuid.UUID,
    payload: ContentPlanItemUpdate,
    session: AsyncSession = Depends(get_session),
) -> ContentPlanItemOut:
    item = await _get_item(session, item_id)
    data = payload.model_dump(exclude_unset=True)
    if "planned_date" in data and data["planned_date"] is not None:
        data["planned_date"] = _utc(data["planned_date"])
    if "title" in data and data["title"] is not None:
        data["title"] = data["title"].strip()
    for key, value in data.items():
        setattr(item, key, value)
    await session.commit()
    await session.refresh(item)
    return ContentPlanItemOut.model_validate(item)


@router.delete(
    "/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Удалить пункт плана",
)
async def delete_item(item_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> None:
    item = await _get_item(session, item_id)
    await session.delete(item)
    await session.commit()
