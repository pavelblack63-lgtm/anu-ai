"""Сводка Dashboard — только фактические данные из БД."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import (
    AudienceSegment,
    BrandVoiceProfile,
    Channel,
    ContentIdea,
    ImportBatch,
    ImportedMessage,
    KnowledgeChunk,
    KnowledgeDocument,
    MediaAsset,
    MessageTheme,
    Rubric,
)
from app.schemas.dashboard import (
    DashboardAnalysis,
    DashboardChannel,
    DashboardIdeas,
    DashboardImport,
    DashboardKnowledge,
    DashboardMedia,
    DashboardMessages,
    DashboardStatus,
    DashboardSummaryOut,
)
from app.services.model_configs import ModelConfigService

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


async def _count(session: AsyncSession, model, *where) -> int:  # type: ignore[no-untyped-def]
    stmt = select(func.count()).select_from(model)
    for condition in where:
        stmt = stmt.where(condition)
    return int((await session.execute(stmt)).scalar_one())


@router.get("/summary", response_model=DashboardSummaryOut, summary="Сводка")
async def dashboard_summary(
    session: AsyncSession = Depends(get_session),
) -> DashboardSummaryOut:
    settings = get_settings()

    channel = await session.scalar(select(Channel).order_by(Channel.created_at).limit(1))

    total_messages = await _count(session, ImportedMessage)
    with_text = await _count(session, ImportedMessage, func.trim(ImportedMessage.text) != "")
    type_rows = (
        await session.execute(
            select(ImportedMessage.message_type, func.count()).group_by(
                ImportedMessage.message_type
            )
        )
    ).all()

    batches = await _count(session, ImportBatch)
    last_batch = await session.scalar(
        select(ImportBatch).order_by(ImportBatch.created_at.desc()).limit(1)
    )

    classified = await _count(session, MessageTheme)
    rubrics = await _count(session, Rubric)
    segments = await _count(session, AudienceSegment)
    brand_voice = (
        await _count(session, BrandVoiceProfile, BrandVoiceProfile.is_active.is_(True))
    ) > 0

    media_total = await _count(session, MediaAsset, MediaAsset.is_active.is_(True))
    media_copied = await _count(session, MediaAsset, MediaAsset.local_path.is_not(None))
    rights_rows = (
        await session.execute(
            select(MediaAsset.rights_status, func.count())
            .where(MediaAsset.is_active.is_(True))
            .group_by(MediaAsset.rights_status)
        )
    ).all()
    media_by_rights = {(status or "unset"): int(count) for status, count in rights_rows}

    ideas_total = await _count(session, ContentIdea)
    idea_rows = (
        await session.execute(select(ContentIdea.status, func.count()).group_by(ContentIdea.status))
    ).all()

    knowledge_docs = await _count(session, KnowledgeDocument)
    knowledge_chunks = await _count(session, KnowledgeChunk)

    # Подключение не проверяем загрузкой страницы: резолвер не вызывает провайдера.
    # text — назначение, которое runtime использует для текстового адаптера.
    text = await ModelConfigService(session).resolve_chain("text")
    llm_source = None
    llm_model = None
    if text.source == "database" and text.base_url and text.model and text.has_key:
        llm_source, llm_model = "database", text.model
    else:
        # Используем ту же пару URL и ключа, что и get_llm_adapter.
        if settings.anymodel_api_key:
            env_base_url = settings.anymodel_base_url
            env_key = settings.anymodel_api_key
            env_model = settings.anymodel_text_model or settings.llm_model_text
        else:
            env_base_url = settings.llm_base_url
            env_key = settings.llm_api_key
            env_model = settings.llm_model_text
        if env_base_url and env_key and env_model:
            llm_source, llm_model = "env", env_model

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
        messages=DashboardMessages(
            total=total_messages,
            with_text=with_text,
            by_type={kind: int(count) for kind, count in type_rows},
        ),
        import_stats=DashboardImport(
            batches=batches,
            last_status=last_batch.status if last_batch else None,
            last_total=last_batch.total_messages if last_batch else None,
            last_imported=last_batch.imported_messages if last_batch else None,
            last_finished_at=last_batch.finished_at if last_batch else None,
        ),
        analysis=DashboardAnalysis(
            classified=classified,
            rubrics=rubrics,
            segments=segments,
            brand_voice=brand_voice,
        ),
        media=DashboardMedia(
            total=media_total,
            copied=media_copied,
            by_rights=media_by_rights,
        ),
        ideas=DashboardIdeas(
            total=ideas_total,
            by_status={status: int(count) for status, count in idea_rows},
        ),
        knowledge=DashboardKnowledge(
            documents=knowledge_docs,
            chunks=knowledge_chunks,
        ),
        status=DashboardStatus(
            database="ok",
            hermes_enabled=settings.hermes_enabled,
            llm_configured=llm_source is not None,
            llm_source=llm_source,
            llm_model=llm_model,
            auth_required=settings.auth_required,
        ),
    )
