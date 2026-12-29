"""Сводка Dashboard — только фактические данные из БД."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import ImportBatch
from app.schemas.dashboard import (
    DashboardChannel,
    DashboardImport,
    DashboardStatus,
    DashboardSummaryOut,
)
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
                username=channel.username,
                title=channel.title,
            )
            if channel
            else None
        ),
        messages=metrics.messages,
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
            hermes_enabled=settings.hermes_enabled,
            llm_configured=llm_source is not None,
            llm_source=llm_source,
            llm_model=llm_model,
            auth_required=settings.auth_required,
        ),
    )
