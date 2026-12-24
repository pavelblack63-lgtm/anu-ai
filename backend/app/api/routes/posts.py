"""Публикации, версии и согласование (§6.10, §17)."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError
from app.agents.orchestrator import Orchestrator
from app.api.deps import get_orchestrator, require_auth, require_editor, require_owner
from app.api.http_errors import adapter_error_to_http
from app.api.rate_limit import rate_limit_ai
from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import Post, User
from app.schemas.posts import (
    ApprovalOut,
    ApprovalRequest,
    FactCheckAdviceRequest,
    FactCheckRequest,
    PostCreate,
    PostOut,
    PostRevisionOut,
    PostUpdate,
    PostVersionOut,
    PublishCheckOut,
    RejectRequest,
    RevisionRequest,
    ScheduleRequest,
)
from app.services.auth import write_audit
from app.services.fact_checks import FactCheckService
from app.services.posts import (
    ApprovalPermissionError,
    PostError,
    PostNotFound,
    PostService,
    PostStateError,
    PublishBlocked,
    post_to_dict,
)
from app.services.revisions import RevisionReworkService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/posts", tags=["posts"])


async def _build_out(session: AsyncSession, service: PostService, post: Post) -> PostOut:
    version = await service.current_version(post.id)
    approval = await service.active_approval(post.id)
    return PostOut(
        **post_to_dict(post),
        current_version=(PostVersionOut.model_validate(version) if version else None),
        approval=ApprovalOut.model_validate(approval) if approval else None,
        fact_check_required=get_settings().fact_check_required,
    )


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PostNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ApprovalPermissionError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, (PostStateError, PublishBlocked)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post(
    "",
    response_model=PostOut,
    status_code=status.HTTP_201_CREATED,
    summary="Создать черновик публикации",
)
async def create_post(
    payload: PostCreate,
    actor: User | None = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> PostOut:
    service = PostService(session)
    try:
        post, _ = await service.create(
            channel_id=payload.channel_id,
            title=payload.title,
            content=payload.content,
            telegram_entities=payload.telegram_entities,
            editor_doc=payload.editor_doc,
            media_ids=[str(item) for item in payload.media_ids] if payload.media_ids else None,
            scheduled_at=payload.scheduled_at,
            rubric_id=payload.rubric_id,
            segment_id=payload.segment_id,
            created_by_id=actor.id if actor else None,
        )
    except Exception as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.get("", response_model=list[PostOut], summary="Список публикаций")
async def list_posts(
    channel_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[PostOut]:
    stmt = select(Post)
    if channel_id is not None:
        stmt = stmt.where(Post.channel_id == channel_id)
    if status_filter:
        stmt = stmt.where(Post.status == status_filter)
    stmt = stmt.order_by(Post.created_at.desc()).limit(limit).offset(offset)
    posts = list((await session.execute(stmt)).scalars().all())
    service = PostService(session)
    return [await _build_out(session, service, post) for post in posts]


@router.get("/{post_id}", response_model=PostOut, summary="Публикация")
async def get_post(post_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> PostOut:
    service = PostService(session)
    try:
        post = await service.get(post_id)
    except PostNotFound as exc:
        raise _http_error(exc) from exc
    return await _build_out(session, service, post)


@router.put("/{post_id}", response_model=PostOut, summary="Новая версия публикации")
async def update_post(
    post_id: uuid.UUID,
    payload: PostUpdate,
    actor: User | None = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> PostOut:
    service = PostService(session)
    data = payload.model_dump(exclude_unset=True)
    if "media_ids" in data and data["media_ids"] is not None:
        data["media_ids"] = [str(item) for item in data["media_ids"]]
    try:
        post, _ = await service.update_content(
            post_id, created_by_id=actor.id if actor else None, **data
        )
    except Exception as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.post("/{post_id}/submit", response_model=PostOut, summary="На согласование")
async def submit_post(post_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> PostOut:
    service = PostService(session)
    try:
        post = await service.submit(post_id)
    except Exception as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.post("/{post_id}/approve", response_model=PostOut, summary="Одобрить (OWNER)")
async def approve_post(
    post_id: uuid.UUID,
    payload: ApprovalRequest | None = None,
    owner: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> PostOut:
    service = PostService(session)
    try:
        before = await service.get(post_id)
        auto_time_assigned = before.scheduled_at is None
        approval = await service.approve(
            post_id,
            owner,
            expected_version_id=payload.expected_version_id if payload else None,
            expected_telegram_target=payload.expected_telegram_target if payload else None,
        )
        # Время уже выбрано согласованием (автослот в approve) → APPROVED → SCHEDULED.
        # Сбой перехода не скрываем: попадёт в лог и в detail аудита.
        auto_schedule_error: str | None = None
        try:
            await service.auto_schedule_after_approval(post_id)
        except PostError as exc:
            auto_schedule_error = str(exc)
            logger.warning(
                "автослот: пост %s одобрен, но не запланирован: %s", post_id, exc, exc_info=True
            )
        post = await service.get(post_id)
    except Exception as exc:
        raise _http_error(exc) from exc
    await write_audit(
        session,
        action="post_approved",
        user_id=owner.id,
        entity="post",
        entity_id=str(post_id),
        detail={
            "approval_id": str(approval.id),
            "telegram_target": approval.telegram_target,
            "scheduled_at": post.scheduled_at.isoformat() if post.scheduled_at else None,
            "auto_time_assigned": auto_time_assigned,
            "auto_schedule_error": auto_schedule_error,
        },
    )
    if auto_time_assigned and post.scheduled_at is not None:
        await write_audit(
            session,
            action="post_auto_scheduled",
            user_id=owner.id,
            entity="post",
            entity_id=str(post_id),
            detail={"scheduled_at": post.scheduled_at.isoformat()},
        )
    await session.commit()
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.post("/{post_id}/reject", response_model=PostOut, summary="Отклонить (OWNER)")
async def reject_post(
    post_id: uuid.UUID,
    payload: RejectRequest | None = None,
    owner: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> PostOut:
    service = PostService(session)
    try:
        post = await service.reject(post_id, owner, payload.reason if payload else None)
    except Exception as exc:
        raise _http_error(exc) from exc
    await write_audit(
        session,
        action="post_rejected",
        user_id=owner.id,
        entity="post",
        entity_id=str(post_id),
        detail={"reason": payload.reason if payload else None},
    )
    await session.commit()
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.post(
    "/{post_id}/revision",
    response_model=PostOut,
    summary="Вернуть на доработку (OWNER/EDITOR)",
)
async def request_revision(
    post_id: uuid.UUID,
    payload: RevisionRequest | None = None,
    actor: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
) -> PostOut:
    """IN_REVIEW → REVISION: согласование аннулируется, создаётся запрос
    на доработку с комментарием. Доработка — новая версия и повторный submit."""
    service = PostService(session)
    comment = payload.comment if payload else None
    try:
        post = await service.request_revision(post_id, actor, comment)
    except Exception as exc:
        raise _http_error(exc) from exc
    await write_audit(
        session,
        action="post_revision_requested",
        user_id=actor.id,
        entity="post",
        entity_id=str(post_id),
        detail={"comment": comment, "round": post.revision_round},
    )
    await session.commit()
    await session.refresh(post, attribute_names=["status"])
    # Правило: любой запрос на доработку сразу переписывается AI (без кнопки).
    if post.status == "REVISION":
        from app.services.auto_rework import auto_rework_post

        reworked, error = await auto_rework_post(session, post_id, actor)
        if reworked is not None:
            await session.commit()
            await session.refresh(reworked)
            return await _build_out(session, service, reworked)
        if error and error != "auto_rework_disabled":
            logger.warning("авто-доработка %s не выполнена: %s", post_id, error)
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.post(
    "/{post_id}/rework",
    response_model=PostOut,
    summary="Доработать с AI (OWNER/EDITOR)",
    dependencies=[Depends(rate_limit_ai)],
)
async def rework_post(
    post_id: uuid.UUID,
    actor: User = Depends(require_editor),
    orchestrator: Orchestrator = Depends(get_orchestrator),
    session: AsyncSession = Depends(get_session),
) -> PostOut:
    """AI переписывает текущую версию по комментарию ревьюера: создаётся
    версия vN+1, публикация возвращается в IN_REVIEW и уведомляет ревьюеров."""
    service = PostService(session)
    try:
        post, _, _meta = await RevisionReworkService(session, orchestrator).rework(post_id, actor)
    except (PostNotFound, PostStateError, ApprovalPermissionError, PublishBlocked) as exc:
        raise _http_error(exc) from exc
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc
    await session.commit()
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.get(
    "/{post_id}/revisions",
    response_model=list[PostRevisionOut],
    summary="История доработок",
)
async def list_revisions(post_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> list:
    service = PostService(session)
    try:
        await service.get(post_id)
    except PostNotFound as exc:
        raise _http_error(exc) from exc
    return await service.list_revisions(post_id)


@router.post("/{post_id}/schedule", response_model=PostOut, summary="Задать время")
async def schedule_post(
    post_id: uuid.UUID,
    payload: ScheduleRequest,
    session: AsyncSession = Depends(get_session),
) -> PostOut:
    service = PostService(session)
    try:
        post = await service.set_schedule(post_id, payload.scheduled_at)
    except Exception as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.post(
    "/{post_id}/mark-scheduled",
    response_model=PostOut,
    summary="APPROVED → SCHEDULED",
)
async def mark_scheduled(
    post_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> PostOut:
    service = PostService(session)
    try:
        post = await service.mark_scheduled(post_id)
    except Exception as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.post("/{post_id}/cancel", response_model=PostOut, summary="Отменить")
async def cancel_post(post_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> PostOut:
    service = PostService(session)
    try:
        post = await service.cancel(post_id)
    except Exception as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(post)
    return await _build_out(session, service, post)


@router.get(
    "/{post_id}/versions",
    response_model=list[PostVersionOut],
    summary="Версии публикации",
)
async def list_versions(post_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> list:
    service = PostService(session)
    try:
        await service.get(post_id)
    except PostNotFound as exc:
        raise _http_error(exc) from exc
    return await service.list_versions(post_id)


@router.get(
    "/{post_id}/publish-check",
    response_model=PublishCheckOut,
    summary="Проверка перед публикацией",
)
async def publish_check(
    post_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> PublishCheckOut:
    service = PostService(session)
    try:
        await service.get(post_id)
    except PostNotFound as exc:
        raise _http_error(exc) from exc
    allowed, reason = await service.publish_check(post_id)
    return PublishCheckOut(post_id=post_id, allowed=allowed, reason=reason)


@router.post("/{post_id}/fact-check", response_model=PostVersionOut)
async def record_fact_check(
    post_id: uuid.UUID,
    payload: FactCheckRequest,
    actor: User = Depends(require_editor),
    session: AsyncSession = Depends(get_session),
) -> PostVersionOut:
    """Ручная проверка текущей версии; AI сам не выдаёт разрешение."""
    try:
        version = await FactCheckService(session).record(post_id, payload, actor)
    except (PostNotFound, PostStateError, ApprovalPermissionError) as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(version)
    return PostVersionOut.model_validate(version)


@router.post(
    "/{post_id}/fact-check/advice",
    response_model=PostVersionOut,
    dependencies=[Depends(rate_limit_ai)],
)
async def suggest_fact_check(
    post_id: uuid.UUID,
    payload: FactCheckAdviceRequest,
    actor: User = Depends(require_editor),
    orchestrator: Orchestrator = Depends(get_orchestrator),
    session: AsyncSession = Depends(get_session),
) -> PostVersionOut:
    """AI-подсказка, а не автоматическое подтверждение достоверности."""
    try:
        version = await FactCheckService(session).advise(
            post_id, payload.expected_version_id, actor, orchestrator
        )
    except (PostNotFound, PostStateError, ApprovalPermissionError) as exc:
        raise _http_error(exc) from exc
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc
    await session.commit()
    await session.refresh(version)
    return PostVersionOut.model_validate(version)
