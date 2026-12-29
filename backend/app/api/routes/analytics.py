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
from app.domain.models import Approval, Post, PublishJob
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
from app.services.channel_metrics import by_status, channel_summary
from app.services.primary_channel import primary_channel

router = APIRouter(prefix="/analytics", tags=["analytics"])

LIMITATIONS = [
    "Просмотры и реакции канала недоступны: их нет в Telegram-экспорте, "
    "а Bot API не предоставляет статистику канала.",
    "Метрики публикаций отражают внутренние задачи MANU (PublishJob), а не охваты Telegram.",
]


@router.get(
    "/overview",
    response_model=AnalyticsOverviewOut,
    summary="Сводная аналитика",
)
async def overview(session: AsyncSession = Depends(get_session)) -> AnalyticsOverviewOut:
    now = datetime.now(UTC)

    channel = await primary_channel(session)
    channel_id = channel.id if channel else None
    metrics = await channel_summary(session, channel_id)
    posts_by_status = await by_status(session, Post, channel_id)
    jobs_by_status = await by_status(session, PublishJob, channel_id)
    approvals_by_status = await by_status(session, Approval, channel_id)
    job_scope = PublishJob.channel_id == channel_id
    published = jobs_by_status.get("published", 0)
    failed = jobs_by_status.get("failed", 0)
    finished = published + failed
    success_rate = round(published / finished * 100, 2) if finished else None

    last_published_at = await session.scalar(
        select(func.max(PublishJob.finished_at)).where(job_scope, PublishJob.status == "published")
    )

    latency_rows = (
        await session.execute(
            select(Approval.approved_at, PublishJob.finished_at)
            .join(PublishJob, PublishJob.approval_id == Approval.id)
            .where(
                job_scope,
                Approval.channel_id == channel_id,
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
        (
            await session.execute(
                select(PublishJob)
                .where(job_scope, PublishJob.status == "needs_review")
                .order_by(PublishJob.created_at.desc())
                .limit(5)
            )
        )
        .scalars()
        .all()
    )

    cutoff = now - timedelta(days=6)
    recent_jobs = (
        (
            await session.execute(
                select(PublishJob).where(job_scope, PublishJob.finished_at >= cutoff)
            )
        )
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

    return AnalyticsOverviewOut(
        generated_at=now,
        channel_title=channel.title if channel else None,
        posts=StatusCounts(total=sum(posts_by_status.values()), by_status=posts_by_status),
        publishing=PublishingMetrics(
            jobs=sum(jobs_by_status.values()),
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
                    status=job.status,
                    error=job.error,
                    created_at=job.created_at,
                )
                for job in needs_review_jobs
            ],
        ),
        approvals=ApprovalMetrics(
            active=approvals_by_status.get("active", 0),
            invalidated=approvals_by_status.get("invalidated", 0),
        ),
        media=MediaMetrics(**metrics.media.model_dump()),
        ideas=StatusCounts(**metrics.ideas.model_dump()),
        knowledge={
            **metrics.knowledge.model_dump(),
            "rubrics": metrics.analysis.rubrics,
            "segments": metrics.analysis.segments,
            "brand_voice": int(metrics.analysis.brand_voice),
        },
        channel=ChannelMetrics(
            messages=metrics.messages.total,
            with_text=metrics.messages.with_text,
            classified=metrics.analysis.classified,
        ),
        limitations=LIMITATIONS,
    )
