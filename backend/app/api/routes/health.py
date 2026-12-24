"""Health check endpoints."""

from __future__ import annotations

import asyncio
import shutil
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.api.deps import get_hermes_health_adapter, get_media_root, require_auth
from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import NotificationOutbox, PublishJob
from app.schemas.analytics import HealthDetailedOut
from app.schemas.telegram import HealthOut
from app.services.app_settings import AppSettingsService
from app.services.model_configs import ModelConfigService

router = APIRouter(tags=["health"])


async def _database_status(session: AsyncSession) -> str:
    """Проверяет доступность БД простым запросом."""
    try:
        await session.execute(text("SELECT 1"))
        return "ok"
    except Exception:
        return "unavailable"


@router.get("/health", response_model=HealthOut, summary="Health check")
async def health(session: AsyncSession = Depends(get_session)) -> HealthOut:
    """Статус приложения и базы данных."""
    settings = get_settings()
    db_status = await _database_status(session)
    status_value = "ok" if db_status == "ok" else "degraded"
    return HealthOut(
        status=status_value,
        app=settings.app_name,
        database=db_status,
        version=__version__,
    )


@router.get("/health/live", summary="Liveness probe")
async def live() -> JSONResponse:
    """Процесс жив (не зависит от БД)."""
    return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "alive"})


@router.get("/health/ready", summary="Readiness probe")
async def ready(session: AsyncSession = Depends(get_session)) -> JSONResponse:
    """Готов принимать запросы (БД доступна)."""
    db_status = await _database_status(session)
    code = status.HTTP_200_OK if db_status == "ok" else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=code, content={"status": db_status})


@router.get(
    "/health/detailed",
    response_model=HealthDetailedOut,
    summary="Расширенный мониторинг",
    dependencies=[Depends(require_auth)],
)
async def detailed_health(
    probe_hermes: bool = Query(default=False),
    session: AsyncSession = Depends(get_session),
) -> HealthDetailedOut:
    """Состояние компонентов без секретов.

    Hermes по умолчанию не опрашивается (probe_hermes=false), чтобы
    мониторинг не висел на сетевом таймауте. С `probe_hermes=true`
    используется короткий таймаут 3 секунды.
    """
    settings = get_settings()

    started = time.perf_counter()
    try:
        await session.execute(text("SELECT 1"))
        db_status = "ok"
    except Exception:
        db_status = "unavailable"
    db_latency_ms = round((time.perf_counter() - started) * 1000, 1)

    if not settings.hermes_enabled:
        hermes = {"status": "disabled", "detail": "HERMES_ENABLED=false"}
    elif not probe_hermes:
        hermes = {
            "status": "configured",
            "detail": "probe_hermes=false; используйте /api/v1/hermes/health",
        }
    else:
        try:
            adapter = get_hermes_health_adapter()
            probe = await adapter.health_check()
            hermes = {"status": probe.status, "detail": probe.detail}
        except Exception as exc:
            hermes = {"status": "unreachable", "detail": str(exc)[:300]}

    def _disk_usage() -> dict:
        root = get_media_root()
        target = root if root.exists() else root.parent
        try:
            usage = shutil.disk_usage(target)
        except OSError as exc:
            return {"status": "unavailable", "detail": str(exc)}
        return {
            "status": "ok" if root.exists() else "missing_root",
            "path": str(root),
            "free_gb": round(usage.free / (1024**3), 2),
            "total_gb": round(usage.total / (1024**3), 2),
        }

    media = await asyncio.to_thread(_disk_usage)

    needs_review = int(
        (
            await session.execute(
                select(func.count())
                .select_from(PublishJob)
                .where(PublishJob.status == "needs_review")
            )
        ).scalar_one()
    )
    sending = int(
        (
            await session.execute(
                select(func.count()).select_from(PublishJob).where(PublishJob.status == "sending")
            )
        ).scalar_one()
    )

    provider_settings = AppSettingsService(session)
    telegram = await provider_settings.telegram()
    publishing = await provider_settings.publishing()
    telegram_bot = {
        "status": "configured"
        if settings.telegram_bot_enabled and telegram.bot_token
        else "not_configured"
    }
    publisher = {"status": "configured" if publishing.ready else "not_configured"}
    llm_source, llm_model = await ModelConfigService(session).text_configuration()
    llm = {
        "status": "configured" if llm_source else "not_configured",
        "source": llm_source,
        "model": llm_model,
    }
    outbox_review = int(await session.scalar(select(func.count()).select_from(NotificationOutbox)
        .where(NotificationOutbox.status == "needs_review")) or 0)
    outbox_failed = int(await session.scalar(select(func.count()).select_from(NotificationOutbox)
        .where(NotificationOutbox.status == "failed")) or 0)

    overall = "ok" if db_status == "ok" else "degraded"
    return HealthDetailedOut(
        status=overall,
        generated_at=datetime.now(UTC),
        version=__version__,
        components={
            "database": {"status": db_status, "latency_ms": db_latency_ms},
            "hermes": hermes,
            "telegram_bot": telegram_bot,
            "publisher": publisher,
            "llm": llm,
            "media": media,
        },
        jobs={"needs_review": needs_review, "sending": sending,
              "outbox_needs_review": outbox_review, "outbox_failed": outbox_failed},
        attention=needs_review > 0 or sending > 0 or outbox_review > 0,
    )
