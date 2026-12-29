"""Общие показатели одного канала для Dashboard и аналитики."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import (
    Approval,
    BrandVoiceProfile,
    ContentIdea,
    ImportedMessage,
    KnowledgeChunk,
    KnowledgeDocument,
    MediaAsset,
    MessageTheme,
    Post,
    PublishJob,
)
from app.schemas.dashboard import (
    DashboardAnalysis,
    DashboardIdeas,
    DashboardKnowledge,
    DashboardMedia,
    DashboardMessages,
)


@dataclass(frozen=True)
class ChannelSummary:
    messages: DashboardMessages
    analysis: DashboardAnalysis
    media: DashboardMedia
    ideas: DashboardIdeas
    knowledge: DashboardKnowledge


async def by_status(
    session: AsyncSession,
    model: type[Post | PublishJob | Approval | ContentIdea],
    channel_id: UUID | None,
) -> dict[str, int]:
    rows = await session.execute(
        select(model.status, func.count())
        .where(model.channel_id == channel_id)
        .group_by(model.status)
    )
    return dict(rows.all())


async def channel_summary(session: AsyncSession, channel_id: UUID | None) -> ChannelSummary:
    # Все внешние ключи channel_id обязательны. None даёт пустую выборку.
    messages = (
        await session.execute(
            select(
                ImportedMessage.message_type,
                func.count(),
                func.count().filter(func.trim(ImportedMessage.text) != ""),
            )
            .where(ImportedMessage.channel_id == channel_id)
            .group_by(ImportedMessage.message_type)
        )
    ).all()
    classified, rubrics, segments = (
        await session.execute(
            select(
                func.count(),
                func.count(MessageTheme.rubric_id.distinct()),
                func.count(MessageTheme.segment_id.distinct()),
            ).where(MessageTheme.channel_id == channel_id)
        )
    ).one()
    voice = await session.scalar(
        select(BrandVoiceProfile.id)
        .where(BrandVoiceProfile.channel_id == channel_id, BrandVoiceProfile.is_active.is_(True))
        .limit(1)
    )
    media = (
        await session.execute(
            select(
                MediaAsset.rights_status,
                func.count(),
                func.count(MediaAsset.local_path),
            )
            .where(MediaAsset.channel_id == channel_id, MediaAsset.is_active.is_(True))
            .group_by(MediaAsset.rights_status)
        )
    ).all()
    ideas = await by_status(session, ContentIdea, channel_id)
    # База знаний общая для редакции, у документов и фрагментов нет channel_id.
    documents, chunks = (
        await session.execute(
            select(
                select(func.count()).select_from(KnowledgeDocument).scalar_subquery(),
                select(func.count()).select_from(KnowledgeChunk).scalar_subquery(),
            )
        )
    ).one()
    return ChannelSummary(
        messages=DashboardMessages(
            total=sum(count for _, count, _ in messages),
            with_text=sum(count for _, _, count in messages),
            by_type={kind: count for kind, count, _ in messages},
        ),
        analysis=DashboardAnalysis(
            classified=classified, rubrics=rubrics, segments=segments, brand_voice=voice is not None
        ),
        media=DashboardMedia(
            total=sum(count for _, count, _ in media),
            copied=sum(count for _, _, count in media),
            by_rights={rights or "unset": count for rights, count, _ in media},
        ),
        ideas=DashboardIdeas(total=sum(ideas.values()), by_status=ideas),
        knowledge=DashboardKnowledge(documents=documents, chunks=chunks),
    )
