"""Анализ канала: рубрикатор, сегменты, Brand Voice Profile, идеи контента."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.adapters.errors import AdapterError
from app.agents.orchestrator import Orchestrator
from app.api.deps import get_orchestrator
from app.api.http_errors import adapter_error_to_http
from app.api.rate_limit import rate_limit_ai
from app.db.session import get_session
from app.domain.models import (
    AudienceSegment,
    BrandVoiceProfile,
    Channel,
    ContentIdea,
    MessageTheme,
    Rubric,
)
from app.schemas.ai import IdeaGenerateRequest, LLMClassificationOut
from app.schemas.analysis import (
    AnalysisReportOut,
    AudienceSegmentCreate,
    AudienceSegmentOut,
    AudienceSegmentUpdate,
    BrandVoiceProfileOut,
    ContentIdeaCreate,
    ContentIdeaOut,
    ContentIdeaUpdate,
    MessageThemeOut,
    RubricCreate,
    RubricOut,
    RubricUpdate,
)
from app.services.channel_analysis import ChannelAnalysisService
from app.services.idea_generator import IdeaGenerator

router = APIRouter(prefix="/analysis", tags=["analysis"])


async def _get_channel(session: AsyncSession, channel_id: uuid.UUID) -> Channel:
    channel = await session.scalar(select(Channel).where(Channel.id == channel_id))
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Канал не найден")
    return channel


# =====================================================================
# Рубрики
# =====================================================================


@router.get("/rubrics", response_model=list[RubricOut], summary="Список рубрик")
async def list_rubrics(
    session: AsyncSession = Depends(get_session),
) -> list[Rubric]:
    """Все рубрики контента (по убыванию приоритета)."""
    result = await session.execute(select(Rubric).order_by(Rubric.priority.desc(), Rubric.name))
    return list(result.scalars().all())


@router.post(
    "/rubrics",
    response_model=RubricOut,
    status_code=status.HTTP_201_CREATED,
    summary="Создать рубрику",
)
async def create_rubric(
    data: RubricCreate,
    session: AsyncSession = Depends(get_session),
) -> Rubric:
    """Создать новую рубрику (§5.3 — доли контента задаёт владелец)."""
    if await session.scalar(select(Rubric).where(Rubric.slug == data.slug)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Рубрика со slug={data.slug!r} уже существует",
        )
    rubric = Rubric(**data.model_dump())
    session.add(rubric)
    await session.commit()
    await session.refresh(rubric)
    return rubric


@router.get("/rubrics/{rubric_id}", response_model=RubricOut, summary="Рубрика")
async def get_rubric(
    rubric_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> Rubric:
    rubric = await session.scalar(select(Rubric).where(Rubric.id == rubric_id))
    if rubric is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Рубрика не найдена")
    return rubric


@router.put("/rubrics/{rubric_id}", response_model=RubricOut, summary="Обновить рубрику")
async def update_rubric(
    rubric_id: uuid.UUID,
    data: RubricUpdate,
    session: AsyncSession = Depends(get_session),
) -> Rubric:
    rubric = await session.scalar(select(Rubric).where(Rubric.id == rubric_id))
    if rubric is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Рубрика не найдена")
    for field_name, value in data.model_dump(exclude_unset=True).items():
        setattr(rubric, field_name, value)
    await session.commit()
    await session.refresh(rubric)
    return rubric


@router.delete(
    "/rubrics/{rubric_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Архивировать/удалить рубрику",
)
async def delete_rubric(
    rubric_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> None:
    rubric = await session.scalar(select(Rubric).where(Rubric.id == rubric_id))
    if rubric is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Рубрика не найдена")
    await session.delete(rubric)
    await session.commit()


# =====================================================================
# Сегменты аудитории
# =====================================================================


@router.get(
    "/segments",
    response_model=list[AudienceSegmentOut],
    summary="Список сегментов аудитории",
)
async def list_segments(
    session: AsyncSession = Depends(get_session),
) -> list[AudienceSegment]:
    result = await session.execute(select(AudienceSegment).order_by(AudienceSegment.code))
    return list(result.scalars().all())


@router.post(
    "/segments",
    response_model=AudienceSegmentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Создать сегмент аудитории",
)
async def create_segment(
    data: AudienceSegmentCreate,
    session: AsyncSession = Depends(get_session),
) -> AudienceSegment:
    if await session.scalar(select(AudienceSegment).where(AudienceSegment.code == data.code)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Сегмент с кодом {data.code!r} уже существует",
        )
    segment = AudienceSegment(**data.model_dump())
    session.add(segment)
    await session.commit()
    await session.refresh(segment)
    return segment


@router.get(
    "/segments/{segment_id}",
    response_model=AudienceSegmentOut,
    summary="Сегмент аудитории",
)
async def get_segment(
    segment_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> AudienceSegment:
    segment = await session.scalar(select(AudienceSegment).where(AudienceSegment.id == segment_id))
    if segment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Сегмент не найден")
    return segment


@router.put(
    "/segments/{segment_id}",
    response_model=AudienceSegmentOut,
    summary="Обновить сегмент",
)
async def update_segment(
    segment_id: uuid.UUID,
    data: AudienceSegmentUpdate,
    session: AsyncSession = Depends(get_session),
) -> AudienceSegment:
    segment = await session.scalar(select(AudienceSegment).where(AudienceSegment.id == segment_id))
    if segment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Сегмент не найден")
    for field_name, value in data.model_dump(exclude_unset=True).items():
        setattr(segment, field_name, value)
    await session.commit()
    await session.refresh(segment)
    return segment


@router.delete(
    "/segments/{segment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Удалить сегмент",
)
async def delete_segment(
    segment_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> None:
    segment = await session.scalar(select(AudienceSegment).where(AudienceSegment.id == segment_id))
    if segment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Сегмент не найден")
    await session.delete(segment)
    await session.commit()


# =====================================================================
# Справочники, классификация и отчёт
# =====================================================================


@router.post(
    "/bootstrap",
    summary="Создать базовые рубрики и сегменты",
)
async def bootstrap_taxonomy(
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Идемпотентно создаёт 3 сегмента аудитории и 9 рубрик (§5.2, §5.3)."""
    service = ChannelAnalysisService(session)
    segments = await service.ensure_base_segments()
    rubrics = await service.ensure_base_rubrics()
    await session.commit()
    return {
        "segments": len(segments),
        "rubrics": len(rubrics),
    }


@router.post(
    "/classify",
    response_model=AnalysisReportOut,
    summary="Классифицировать сообщения канала",
)
async def classify_channel_messages(
    channel_id: uuid.UUID = Query(..., description="Внутренний UUID канала"),
    limit: int | None = Query(default=None, ge=1, description="Ограничить число сообщений"),
    session: AsyncSession = Depends(get_session),
) -> AnalysisReportOut:
    """Тематическое профилирование сообщений канала.

    Классификация по эвристике ключевых слов. Для каждой метки сохраняются
    метод, confidence и найденные ключевые слова; все выводы содержат
    `source_ref = telegram_message_id` (§5.5).
    """
    await _get_channel(session, channel_id)

    service = ChannelAnalysisService(session)
    await service.ensure_base_segments()
    await service.ensure_base_rubrics()

    report = await service.classify_messages(channel_id, limit=limit)
    await session.commit()
    return AnalysisReportOut.model_validate(report)


@router.post(
    "/classify-llm",
    response_model=LLMClassificationOut,
    summary="Классифицировать сообщения через AI-модель",
    dependencies=[Depends(rate_limit_ai)],
)
async def classify_channel_messages_llm(
    channel_id: uuid.UUID = Query(..., description="Внутренний UUID канала"),
    limit: int | None = Query(default=None, ge=1, description="Ограничить число сообщений"),
    batch_size: int = Query(default=20, ge=1, le=50, description="Сообщений в пакете"),
    session: AsyncSession = Depends(get_session),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> LLMClassificationOut:
    """LLM-классификация сообщений с сохранением меток (classification_method=llm).

    Требует доступного AI-исполнителя (Hermes или LLM). При недоступности —
    503; при ошибке провайдера — 502. Ошибки отдельных пакетов возвращаются
    в `errors`, остальные сообщения классифицируются.
    """
    await _get_channel(session, channel_id)
    service = ChannelAnalysisService(session)
    try:
        outcome = await service.classify_messages_llm(
            channel_id, orchestrator, limit=limit, batch_size=batch_size
        )
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc

    await session.commit()
    return LLMClassificationOut(
        report=AnalysisReportOut.model_validate(outcome.report),
        errors=outcome.errors,
        batches=outcome.batches,
        messages_sent=outcome.messages_sent,
        classification_method=outcome.classification_method,
    )


@router.get(
    "/report",
    response_model=AnalysisReportOut,
    summary="Отчёт анализа канала",
)
async def get_analysis_report(
    channel_id: uuid.UUID = Query(..., description="Внутренний UUID канала"),
    session: AsyncSession = Depends(get_session),
) -> AnalysisReportOut:
    """Отчёт по уже сохранённым меткам (без изменения данных)."""
    await _get_channel(session, channel_id)
    service = ChannelAnalysisService(session)
    report = await service.summarize(channel_id)
    return AnalysisReportOut.model_validate(report)


@router.get(
    "/themes",
    response_model=list[MessageThemeOut],
    summary="Тематические метки сообщений",
)
async def list_message_themes(
    channel_id: uuid.UUID = Query(..., description="Внутренний UUID канала"),
    rubric: str | None = Query(default=None, description="Фильтр по названию рубрики"),
    segment: str | None = Query(default=None, description="Фильтр по коду сегмента"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[MessageTheme]:
    """Список тематических меток с фильтрацией."""
    stmt = select(MessageTheme).where(MessageTheme.channel_id == channel_id)
    if rubric:
        stmt = stmt.join(Rubric, Rubric.id == MessageTheme.rubric_id).where(Rubric.name == rubric)
    if segment:
        stmt = stmt.join(AudienceSegment, AudienceSegment.id == MessageTheme.segment_id).where(
            AudienceSegment.code == segment
        )
    stmt = stmt.order_by(MessageTheme.classified_at.desc()).limit(limit).offset(offset)
    result = await session.execute(stmt)
    return list(result.scalars().all())


# =====================================================================
# Brand Voice Profile
# =====================================================================


@router.post(
    "/brand-voice",
    response_model=BrandVoiceProfileOut,
    summary="Построить Brand Voice Profile",
)
async def build_brand_voice(
    channel_id: uuid.UUID = Query(..., description="Внутренний UUID канала"),
    session: AsyncSession = Depends(get_session),
) -> BrandVoiceProfile:
    """Строит профиль авторского стиля на основе реальных публикаций канала."""
    await _get_channel(session, channel_id)
    service = ChannelAnalysisService(session)
    profile = await service.build_brand_voice_profile(channel_id)
    await session.commit()

    result = await session.execute(
        select(BrandVoiceProfile)
        .options(selectinload(BrandVoiceProfile.examples))
        .where(BrandVoiceProfile.id == profile.id)
    )
    return result.scalar_one()


@router.get(
    "/brand-voice",
    response_model=BrandVoiceProfileOut | None,
    summary="Текущий Brand Voice Profile",
)
async def get_brand_voice(
    channel_id: uuid.UUID = Query(..., description="Внутренний UUID канала"),
    session: AsyncSession = Depends(get_session),
) -> BrandVoiceProfile | None:
    """Возвращает активный профиль стиля канала (если построен)."""
    result = await session.execute(
        select(BrandVoiceProfile)
        .options(selectinload(BrandVoiceProfile.examples))
        .where(
            BrandVoiceProfile.channel_id == channel_id,
            BrandVoiceProfile.is_active.is_(True),
        )
        .order_by(BrandVoiceProfile.version.desc())
        .limit(1)
    )
    return result.scalars().first()


# =====================================================================
# Идеи контента
# =====================================================================


@router.post(
    "/ideas",
    response_model=ContentIdeaOut,
    status_code=status.HTTP_201_CREATED,
    summary="Создать идею контента",
)
async def create_content_idea(
    data: ContentIdeaCreate,
    session: AsyncSession = Depends(get_session),
) -> ContentIdea:
    await _get_channel(session, data.channel_id)
    idea = ContentIdea(**data.model_dump())
    session.add(idea)
    await session.commit()
    await session.refresh(idea)
    return idea


@router.get(
    "/ideas",
    response_model=list[ContentIdeaOut],
    summary="Список идей контента",
)
async def list_content_ideas(
    channel_id: uuid.UUID | None = Query(default=None, description="Фильтр по каналу"),
    status_filter: str | None = Query(
        default=None, alias="status", description="Фильтр по статусу"
    ),
    segment: str | None = Query(default=None, description="Фильтр по коду сегмента"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[ContentIdea]:
    stmt = select(ContentIdea)
    if channel_id is not None:
        stmt = stmt.where(ContentIdea.channel_id == channel_id)
    if status_filter:
        stmt = stmt.where(ContentIdea.status == status_filter)
    if segment:
        stmt = stmt.join(AudienceSegment, AudienceSegment.id == ContentIdea.segment_id).where(
            AudienceSegment.code == segment
        )
    stmt = stmt.order_by(ContentIdea.priority.desc(), ContentIdea.created_at.desc())
    stmt = stmt.limit(limit).offset(offset)
    result = await session.execute(stmt)
    return list(result.scalars().all())


@router.post(
    "/ideas/generate",
    response_model=list[ContentIdeaOut],
    status_code=status.HTTP_201_CREATED,
    summary="Сгенерировать идеи контента",
    dependencies=[Depends(rate_limit_ai)],
)
async def generate_content_ideas(
    request: IdeaGenerateRequest,
    session: AsyncSession = Depends(get_session),
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> list[ContentIdea]:
    """Генерирует идеи через AI-исполнитель и сохраняет их как `proposed`."""
    await _get_channel(session, request.channel_id)
    generator = IdeaGenerator(session, orchestrator)
    try:
        ideas = await generator.generate(
            request.channel_id,
            count=request.count,
            segment=request.segment,
            rubric=request.rubric,
            goal=request.goal,
            season=request.season,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc

    await session.commit()
    for idea in ideas:
        await session.refresh(idea)
    return ideas


@router.get("/ideas/{idea_id}", response_model=ContentIdeaOut, summary="Идея контента")
async def get_content_idea(
    idea_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> ContentIdea:
    idea = await session.scalar(select(ContentIdea).where(ContentIdea.id == idea_id))
    if idea is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Идея не найдена")
    return idea


@router.put(
    "/ideas/{idea_id}",
    response_model=ContentIdeaOut,
    summary="Обновить идею контента",
)
async def update_content_idea(
    idea_id: uuid.UUID,
    data: ContentIdeaUpdate,
    session: AsyncSession = Depends(get_session),
) -> ContentIdea:
    idea = await session.scalar(select(ContentIdea).where(ContentIdea.id == idea_id))
    if idea is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Идея не найдена")
    for field_name, value in data.model_dump(exclude_unset=True).items():
        setattr(idea, field_name, value)
    await session.commit()
    await session.refresh(idea)
    return idea


@router.delete(
    "/ideas/{idea_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Удалить идею контента",
)
async def delete_content_idea(
    idea_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> None:
    idea = await session.scalar(select(ContentIdea).where(ContentIdea.id == idea_id))
    if idea is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Идея не найдена")
    await session.delete(idea)
    await session.commit()
