"""Сводка Dashboard — только фактические данные из БД."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import ImportBatch, ImportedMessage
from app.schemas.dashboard import (
    DashboardChannel,
    DashboardImport,
    DashboardMonth,
    DashboardStatus,
    DashboardSummaryOut,
)
from app.services.ai_runtime import codex_configured
from app.services.channel_metrics import channel_summary
from app.services.model_configs import ModelConfigService
from app.services.primary_channel import primary_channel

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummaryOut, summary="Сводка")
async def dashboard_summary(
    session: AsyncSession = Depends(get_session),
) -> DashboardSummaryOut:
    settings = get_settings()

    channel = await primary_channel(session)
    channel_id = channel.id if channel else None
    metrics = await channel_summary(session, channel_id)
    # Даты архива импортируются в UTC. Группируем в том же часовом поясе
    # независимо от часового пояса сеанса PostgreSQL.
    month = func.to_char(func.timezone("UTC", ImportedMessage.date), "YYYY-MM")
    activity = await session.execute(
        select(month, func.count(), func.count().filter(func.trim(ImportedMessage.text) != ""))
        .where(ImportedMessage.channel_id == channel_id)
        .group_by(month)
        .order_by(month)
    )
    batches = await session.scalar(
        select(func.count()).select_from(ImportBatch).where(ImportBatch.channel_id == channel_id)
    )
    last_batch = await session.scalar(
        select(ImportBatch)
        .where(ImportBatch.channel_id == channel_id)
        .order_by(ImportBatch.created_at.desc())
        .limit(1)
    )

    # Не выполняем запрос к провайдеру при каждом открытии Dashboard.
    llm_source, llm_model = await ModelConfigService(session).text_configuration()

    return DashboardSummaryOut(
        channel=(
            DashboardChannel(
                id=channel.id,
                telegram_id=channel.telegram_id,
                username=channel.username or settings.telegram_channel_username.lstrip("@") or None,
                title=channel.title,
            )
            if channel
            else None
        ),
        messages=metrics.messages,
        activity=[
            DashboardMonth(month=bucket, total=total, with_text=with_text)
            for bucket, total, with_text in activity
        ],
        import_stats=DashboardImport(
            batches=batches,
            last_status=last_batch.status if last_batch else None,
            last_total=last_batch.total_messages if last_batch else None,
            last_imported=last_batch.imported_messages if last_batch else None,
            last_finished_at=last_batch.finished_at if last_batch else None,
        ),
        analysis=metrics.analysis,
        media=metrics.media,
        ideas=metrics.ideas,
        knowledge=metrics.knowledge,
        status=DashboardStatus(
            database="ok",
            codex_configured=codex_configured(),
            llm_configured=llm_source is not None,
            llm_source=llm_source,
            llm_model=llm_model,
            auth_required=settings.auth_required,
        ),
    )
