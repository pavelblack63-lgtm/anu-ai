"""Research Engine: источники, утверждения, привязка к публикациям (§6.4)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_auth, require_owner
from app.db.session import get_session
from app.domain.models import User
from app.schemas.research import (
    ClaimAttach,
    ClaimCreate,
    ClaimUpdate,
    PostResearchSummaryOut,
    ResearchClaimOut,
    ResearchSourceCreate,
    ResearchSourceOut,
    ResearchSourceRef,
    ResearchSourceUpdate,
)
from app.services.research import (
    ClaimNotFound,
    ResearchError,
    ResearchPostNotFound,
    ResearchService,
    SourceNotFound,
)

router = APIRouter(prefix="/research", tags=["research"])


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (SourceNotFound, ClaimNotFound, ResearchPostNotFound)):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ResearchError):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


async def _claim_out(session: AsyncSession, claim) -> ResearchClaimOut:
    """Утверждение вместе с краткой ссылкой на источник."""
    service = ResearchService(session)
    source = await service.get_source(claim.source_id)
    out = ResearchClaimOut.model_validate(claim)
    out.source = ResearchSourceRef.model_validate(source)
    return out


# ---------------------------------------------------------------- Источники


@router.post(
    "/sources",
    response_model=ResearchSourceOut,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить источник исследования",
)
async def create_source(
    payload: ResearchSourceCreate,
    actor: User | None = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> ResearchSourceOut:
    service = ResearchService(session)
    try:
        source = await service.create_source(
            title=payload.title,
            url=payload.url,
            summary=payload.summary,
            source_type=payload.source_type,
            trust_level=payload.trust_level,
            author=payload.author,
            published_at=payload.published_at,
            key_points=payload.key_points,
            topics=payload.topics,
            created_by_id=actor.id if actor else None,
        )
    except ResearchError as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(source)
    return ResearchSourceOut.model_validate(source)


@router.get(
    "/sources",
    response_model=list[ResearchSourceOut],
    summary="Список источников",
)
async def list_sources(
    q: str | None = Query(default=None, description="Поиск по заголовку и описанию"),
    source_type: str | None = Query(default=None),
    min_trust: int | None = Query(default=None, ge=1, le=5),
    topic: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[ResearchSourceOut]:
    service = ResearchService(session)
    sources = await service.list_sources(
        q=q,
        source_type=source_type,
        min_trust=min_trust,
        topic=topic,
        limit=limit,
        offset=offset,
    )
    return [ResearchSourceOut.model_validate(item) for item in sources]


@router.get("/sources/{source_id}", response_model=ResearchSourceOut, summary="Источник")
async def get_source(
    source_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> ResearchSourceOut:
    service = ResearchService(session)
    try:
        source = await service.get_source(source_id)
    except ResearchError as exc:
        raise _http_error(exc) from exc
    return ResearchSourceOut.model_validate(source)


@router.patch("/sources/{source_id}", response_model=ResearchSourceOut, summary="Обновить источник")
async def update_source(
    source_id: uuid.UUID,
    payload: ResearchSourceUpdate,
    session: AsyncSession = Depends(get_session),
) -> ResearchSourceOut:
    service = ResearchService(session)
    try:
        source = await service.update_source(
            source_id, **payload.model_dump(exclude_unset=True)
        )
    except ResearchError as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(source)
    return ResearchSourceOut.model_validate(source)


@router.delete(
    "/sources/{source_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Удалить источник вместе с утверждениями",
)
async def delete_source(
    source_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> None:
    service = ResearchService(session)
    try:
        await service.delete_source(source_id)
    except ResearchError as exc:
        raise _http_error(exc) from exc
    await session.commit()


# -------------------------------------------------------------- Утверждения


@router.post(
    "/sources/{source_id}/claims",
    response_model=ResearchClaimOut,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить утверждение из источника",
)
async def add_claim(
    source_id: uuid.UUID,
    payload: ClaimCreate,
    session: AsyncSession = Depends(get_session),
) -> ResearchClaimOut:
    service = ResearchService(session)
    try:
        claim = await service.add_claim(
            source_id,
            text=payload.text,
            claim_type=payload.claim_type,
            post_id=payload.post_id,
            notes=payload.notes,
        )
    except ResearchError as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(claim)
    return await _claim_out(session, claim)


@router.get("/claims", response_model=list[ResearchClaimOut], summary="Список утверждений")
async def list_claims(
    source_id: uuid.UUID | None = Query(default=None),
    post_id: uuid.UUID | None = Query(default=None),
    claim_type: str | None = Query(default=None),
    verified: bool | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[ResearchClaimOut]:
    service = ResearchService(session)
    claims = await service.list_claims(
        source_id=source_id,
        post_id=post_id,
        claim_type=claim_type,
        verified=verified,
        limit=limit,
        offset=offset,
    )
    return [await _claim_out(session, claim) for claim in claims]


@router.get("/claims/{claim_id}", response_model=ResearchClaimOut, summary="Утверждение")
async def get_claim(
    claim_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> ResearchClaimOut:
    service = ResearchService(session)
    try:
        claim = await service.get_claim(claim_id)
    except ResearchError as exc:
        raise _http_error(exc) from exc
    return await _claim_out(session, claim)


@router.patch("/claims/{claim_id}", response_model=ResearchClaimOut, summary="Обновить утверждение")
async def update_claim(
    claim_id: uuid.UUID,
    payload: ClaimUpdate,
    session: AsyncSession = Depends(get_session),
) -> ResearchClaimOut:
    service = ResearchService(session)
    try:
        claim = await service.update_claim(claim_id, **payload.model_dump(exclude_unset=True))
    except ResearchError as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(claim)
    return await _claim_out(session, claim)


@router.delete(
    "/claims/{claim_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Удалить утверждение",
)
async def delete_claim(
    claim_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> None:
    service = ResearchService(session)
    try:
        await service.delete_claim(claim_id)
    except ResearchError as exc:
        raise _http_error(exc) from exc
    await session.commit()


@router.post(
    "/claims/{claim_id}/attach",
    response_model=ResearchClaimOut,
    summary="Прикрепить утверждение к публикации",
)
async def attach_claim(
    claim_id: uuid.UUID,
    payload: ClaimAttach,
    session: AsyncSession = Depends(get_session),
) -> ResearchClaimOut:
    service = ResearchService(session)
    try:
        claim = await service.attach_claim(claim_id, payload.post_id)
    except ResearchError as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(claim)
    return await _claim_out(session, claim)


@router.post(
    "/claims/{claim_id}/detach",
    response_model=ResearchClaimOut,
    summary="Снять привязку к публикации",
)
async def detach_claim(
    claim_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> ResearchClaimOut:
    service = ResearchService(session)
    try:
        claim = await service.detach_claim(claim_id)
    except ResearchError as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(claim)
    return await _claim_out(session, claim)


@router.post(
    "/claims/{claim_id}/verify",
    response_model=ResearchClaimOut,
    summary="Подтвердить утверждение (OWNER)",
)
async def verify_claim(
    claim_id: uuid.UUID,
    actor: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> ResearchClaimOut:
    service = ResearchService(session)
    try:
        claim = await service.verify_claim(claim_id, actor)
    except ResearchError as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(claim)
    return await _claim_out(session, claim)


# ------------------------------------------------- Сводка по публикации


@router.get(
    "/posts/{post_id}",
    response_model=PostResearchSummaryOut,
    summary="Исследование, прикреплённое к публикации",
)
async def post_research(
    post_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> PostResearchSummaryOut:
    service = ResearchService(session)
    try:
        data = await service.post_research(post_id)
    except ResearchError as exc:
        raise _http_error(exc) from exc
    claims = [await _claim_out(session, claim) for claim in data["claims"]]
    return PostResearchSummaryOut(
        post_id=data["post_id"],
        claims=claims,
        total=data["total"],
        by_type=data["by_type"],
        unverified=data["unverified"],
        sources=[ResearchSourceRef.model_validate(item) for item in data["sources"]],
    )
