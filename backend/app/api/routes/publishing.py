"""Publishing Engine: единственный путь публикации (Этап 9)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.storage.local import LocalStorageAdapter
from app.adapters.telegram.publisher import TelegramPublisher
from app.api.deps import get_storage_adapter, get_telegram_publisher, require_owner
from app.db.session import get_session
from app.domain.models import User
from app.schemas.publishing import (
    PublishingStatusOut,
    PublishJobOut,
    ResolvePublishRequest,
)
from app.services.app_settings import AppSettingsService
from app.services.auth import write_audit
from app.services.posts import PublishBlocked
from app.services.publishing import (
    PublisherNotConfigured,
    PublishFailed,
    PublishingError,
    PublishingService,
)

router = APIRouter(prefix="/publishing", tags=["publishing"])


async def _service(
    session: AsyncSession,
    publisher: TelegramPublisher | None,
    storage: LocalStorageAdapter,
) -> PublishingService:
    """Единый runtime-источник канала: AppSettingsService (БД → .env)."""
    resolved = await AppSettingsService(session).publishing()
    return PublishingService(session, publisher, storage, resolved.channel)


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PublisherNotConfigured):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, PublishFailed):
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{exc} (job_id={exc.job.id})",
        )
    if isinstance(exc, PublishBlocked):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, PublishingError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/status", response_model=PublishingStatusOut, summary="Статус публикации (OWNER)")
async def publishing_status(
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> PublishingStatusOut:
    resolved = await AppSettingsService(session).publishing()
    return PublishingStatusOut(
        configured=resolved.ready,
        token_configured=bool(resolved.token),
        channel_configured=bool(resolved.channel),
        token_hint=resolved.token_hint,
        channel=resolved.channel,
        source=resolved.source,
    )


@router.post(
    "/posts/{post_id}",
    response_model=PublishJobOut,
    summary="Опубликовать (OWNER)",
)
async def publish_post(
    post_id: uuid.UUID,
    owner: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
    publisher: TelegramPublisher | None = Depends(get_telegram_publisher),
    storage: LocalStorageAdapter = Depends(get_storage_adapter),
) -> PublishJobOut:
    """Публикует только APPROVED/SCHEDULED с валидным approval.

    Возможные ответы:
      * 200 + status=published — успех (или идемпотентный повтор);
      * 200 + status=needs_review — результат неизвестен, нужна сверка;
      * 409 — публикация запрещена (статус/approval/media/повтор);
      * 502 — определённый отказ Telegram (job failed);
      * 503 — не настроен токен/канал.
    """
    service = await _service(session, publisher, storage)
    try:
        job = await service.publish(post_id)
    except PublishFailed as exc:
        await write_audit(
            session,
            action="publish_failed",
            user_id=owner.id,
            entity="post",
            entity_id=str(post_id),
            detail={
                "job_id": str(exc.job.id), "error": str(exc),
                "telegram_target": exc.job.telegram_target,
            },
        )
        await session.commit()
        raise _map_error(exc) from exc
    except Exception as exc:
        raise _map_error(exc) from exc
    await write_audit(
        session,
        action=f"publish_{job.status}",
        user_id=owner.id,
        entity="post",
        entity_id=str(post_id),
        detail={
            "job_id": str(job.id),
            "message_id": job.telegram_message_id,
            "telegram_target": job.telegram_target,
            "attempt": job.attempt,
        },
    )
    await session.commit()
    return PublishJobOut.model_validate(job)


@router.get("/jobs", response_model=list[PublishJobOut], summary="Задачи публикации")
async def list_jobs(
    post_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[PublishJobOut]:
    service = await _service(session, None, get_storage_adapter())
    jobs = await service.list_jobs(
        post_id=post_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return [PublishJobOut.model_validate(job) for job in jobs]


@router.get("/jobs/{job_id}", response_model=PublishJobOut, summary="Задача публикации")
async def get_job(job_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> PublishJobOut:
    service = await _service(session, None, get_storage_adapter())
    try:
        job = await service.get_job(job_id)
    except PublishingError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return PublishJobOut.model_validate(job)


@router.post(
    "/jobs/{job_id}/resolve",
    response_model=PublishJobOut,
    summary="Ручная сверка результата (OWNER)",
)
async def resolve_job(
    job_id: uuid.UUID,
    payload: ResolvePublishRequest,
    owner: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> PublishJobOut:
    service = await _service(session, None, get_storage_adapter())
    try:
        job = await service.resolve(
            job_id,
            outcome=payload.outcome,
            telegram_message_id=payload.telegram_message_id,
            note=payload.note,
        )
    except Exception as exc:
        raise _map_error(exc) from exc
    await write_audit(
        session,
        action=f"publish_resolved_{payload.outcome}",
        user_id=owner.id,
        entity="publish_job",
        entity_id=str(job_id),
        detail={
            "post_id": str(job.post_id), "note": payload.note,
            "telegram_target": job.telegram_target,
        },
    )
    await session.commit()
    return PublishJobOut.model_validate(job)
