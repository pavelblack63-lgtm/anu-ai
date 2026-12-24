"""Аналитика публикаций и редакционного процесса (Этап 10).

Только внутренние факты MANU: статусы, задачи, согласования, медиа.
Просмотры/реакции канала недоступны: их нет в экспорте, а Bot API не
отдаёт статистику канала — это явно указано в `limitations`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.domain.models import (
    Approval,
    AudienceSegment,
    BrandVoiceProfile,
    Channel,
    ContentIdea,
    ImportedMessage,
    KnowledgeChunk,
    KnowledgeDocument,
    MediaAsset,
    MessageTheme,
    Post,
    PublishJob,
    Rubric,
)
from app.schemas.analytics import (
    AnalyticsOverviewOut,
    ApprovalMetrics,
    ChannelMetrics,
    DailyPublish,
    JobBrief,
    MediaMetrics,
    PublishingMetrics,
    StatusCounts,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])

LIMITATIONS = [
    "Просмотры и реакции канала недоступны: их нет в Telegram-экспорте, "
    "а Bot API не предоставляет статистику канала.",
    "Метрики публикаций отражают внутренние задачи MANU (PublishJob), а не охваты Telegram.",
]


async def _count(session: AsyncSession, model, *where) -> int:  # type: ignore[no-untyped-def]
    stmt = select(func.count()).select_from(model)
    for condition in where:
        stmt = stmt.where(condition)
    return int((await session.execute(stmt)).scalar_one())


async def _by_status(session: AsyncSession, model) -> dict[str, int]:  # type: ignore[no-untyped-def]
    rows = (await session.execute(select(model.status, func.count()).group_by(model.status))).all()
    return {str(status): int(count) for status, count in rows}


@router.get(
    "/overview",
    response_model=AnalyticsOverviewOut,
    summary="Сводная аналитика",
)
async def overview(session: AsyncSession = Depends(get_session)) -> AnalyticsOverviewOut:
    now = datetime.now(UTC)

    posts_total = await _count(session, Post)
    posts_by_status = await _by_status(session, Post)

    jobs_total = await _count(session, PublishJob)
    jobs_by_status = await _by_status(session, PublishJob)
    published = jobs_by_status.get("published", 0)
    failed = jobs_by_status.get("failed", 0)
    finished = published + failed
    success_rate = round(published / finished * 100, 2) if finished else None

    last_published_at = await session.scalar(
        select(func.max(PublishJob.finished_at)).where(PublishJob.status == "published")
    )

    latency_rows = (
        await session.execute(
            select(Approval.approved_at, PublishJob.finished_at)
            .join(PublishJob, PublishJob.approval_id == Approval.id)
            .where(
                PublishJob.status == "published",
                PublishJob.finished_at.is_not(None),
            )
        )
    ).all()
    latencies = [
        (finished_at - approved_at).total_seconds()
        for approved_at, finished_at in latency_rows
        if approved_at and finished_at and finished_at >= approved_at
    ]
    avg_latency = round(sum(latencies) / len(latencies), 1) if latencies else None

    needs_review = jobs_by_status.get("needs_review", 0)
    needs_review_jobs = (
        await session.execute(
            select(PublishJob, Post.title)
            .join(Post, Post.id == PublishJob.post_id)
            .where(PublishJob.status == "needs_review")
            .order_by(PublishJob.created_at.desc())
            .limit(5)
        )
    ).all()

    cutoff = now - timedelta(days=6)
    recent_jobs = (
        (await session.execute(select(PublishJob).where(PublishJob.finished_at >= cutoff)))
        .scalars()
        .all()
    )
    daily_map: dict[str, dict[str, int]] = {}
    for offset in range(6, -1, -1):
        day = (now - timedelta(days=offset)).date().isoformat()
        daily_map[day] = {"published": 0, "failed": 0, "needs_review": 0}
    for job in recent_jobs:
        if job.finished_at is None:
            continue
        key = job.finished_at.date().isoformat()
        bucket = daily_map.get(key)
        if bucket is not None and job.status in bucket:
            bucket[job.status] += 1
    daily = [
        DailyPublish(
            date=day,
            published=values["published"],
            failed=values["failed"],
            needs_review=values["needs_review"],
        )
        for day, values in daily_map.items()
    ]

    approvals_by_status = await _by_status(session, Approval)

    media_total = await _count(session, MediaAsset, MediaAsset.is_active.is_(True))
    media_copied = await _count(session, MediaAsset, MediaAsset.local_path.is_not(None))
    media_rows = (
        await session.execute(
            select(MediaAsset.rights_status, func.count())
            .where(MediaAsset.is_active.is_(True))
            .group_by(MediaAsset.rights_status)
        )
    ).all()
    media_by_rights = {(status or "unset"): int(count) for status, count in media_rows}

    ideas_total = await _count(session, ContentIdea)
    ideas_by_status = await _by_status(session, ContentIdea)

    channel = await session.scalar(select(Channel).order_by(Channel.created_at).limit(1))
    messages_total = await _count(session, ImportedMessage)
    messages_with_text = await _count(
        session, ImportedMessage, func.trim(ImportedMessage.text) != ""
    )
    classified = await _count(session, MessageTheme)

    # Запрашиваем счётчики для полноты (рубрики/сегменты/Brand Voice)
    rubrics = await _count(session, Rubric)
    segments = await _count(session, AudienceSegment)
    brand_voice = (
        await _count(session, BrandVoiceProfile, BrandVoiceProfile.is_active.is_(True)) > 0
    )

    return AnalyticsOverviewOut(
        generated_at=now,
        channel_title=channel.title if channel else None,
        posts=StatusCounts(total=posts_total, by_status=posts_by_status),
        publishing=PublishingMetrics(
            jobs=jobs_total,
            by_status=jobs_by_status,
            success_rate_percent=success_rate,
            needs_review=needs_review,
            last_published_at=last_published_at,
            avg_approval_to_publish_seconds=avg_latency,
            daily=daily,
            needs_review_jobs=[
                JobBrief(
                    id=job.id,
                    post_id=job.post_id,
                    post_title=post_title,
                    telegram_target=job.telegram_target,
                    started_at=job.started_at,
                    status=job.status,
                    error=job.error,
                    created_at=job.created_at,
                )
                for job, post_title in needs_review_jobs
            ],
        ),
        approvals=ApprovalMetrics(
            active=approvals_by_status.get("active", 0),
            invalidated=approvals_by_status.get("invalidated", 0),
        ),
        media=MediaMetrics(
            total=media_total,
            copied=media_copied,
            by_rights=media_by_rights,
        ),
        ideas=StatusCounts(total=ideas_total, by_status=ideas_by_status),
        knowledge={
            "documents": await _count(session, KnowledgeDocument),
            "chunks": await _count(session, KnowledgeChunk),
            "rubrics": rubrics,
            "segments": segments,
            "brand_voice": 1 if brand_voice else 0,
        },
        channel=ChannelMetrics(
            messages=messages_total,
            with_text=messages_with_text,
            classified=classified,
        ),
        limitations=LIMITATIONS,
    )
