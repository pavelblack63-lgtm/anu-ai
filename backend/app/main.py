"""MANU AI — FastAPI application."""

from __future__ import annotations

import inspect
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.api.deps import close_adapters, require_auth
from app.api.routes import (
    agents,
    analysis,
    analytics,
    audit,
    auth_routes,
    calendar,
    channels,
    content_plan,
    dashboard,
    giveaways,
    health,
    hermes,
    hourly_posts,
    import_routes,
    knowledge,
    media,
    messages,
    models,
    posts,
    publishing,
    research,
    settings_routes,
    telegram_bot,
    users,
)
from app.core.config import get_settings
from app.db.session import dispose_engine, init_models

logger = logging.getLogger("manu")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Инициализация при старте, очистка при остановке."""
    settings = get_settings()
    logger.info("MANU AI starting (env=%s, version=%s)", settings.environment, __version__)

    # Для разработки/тестов создаём таблицы автоматически.
    # В production — только `alembic upgrade head` (см. docs/DEPLOYMENT.md).
    if settings.environment != "production":
        await init_models()
        logger.info("Database tables ensured (development mode)")

    yield

    await close_adapters()
    await dispose_engine()
    logger.info("MANU AI stopped")


def create_app() -> FastAPI:
    """Фабрика приложения (используется в тестах)."""
    settings = get_settings()

    app_kwargs: dict[str, Any] = {
        "title": settings.app_name,
        "version": __version__,
        "description": (
            "MANU AI — интеллектуальная платформа управления Telegram-каналом "
            "@manustylist. Первый вертикальный срез: импорт архива, "
            "просмотр истории, отчёт импорта."
        ),
        "docs_url": "/docs" if settings.environment != "production" else None,
        "redoc_url": "/redoc" if settings.environment != "production" else None,
        "lifespan": lifespan,
    }
    # FastAPI ≥0.165 включает нативную OTel-телеметрию, которая падает на
    # несовместимой версии opentelemetry-api и роняет КАЖДЫЙ запрос.
    # Телеметрия проекту не нужна — выключаем, если параметр поддерживается.
    if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
        app_kwargs["telemetry"] = {"tracing": False, "metrics": False, "logging": False}
    app = FastAPI(**app_kwargs)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def _log_requests(request: Request, call_next):  # type: ignore[no-untyped-def]
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled error on %s %s", request.method, request.url.path)
            return JSONResponse(status_code=500, content={"detail": "Internal server error"})
        logger.info("%s %s -> %s", request.method, request.url.path, response.status_code)
        return response

    # Публичные маршруты
    app.include_router(health.router, prefix="/api/v1")
    app.include_router(auth_routes.router, prefix="/api/v1")
    app.include_router(settings_routes.router, prefix="/api/v1")

    # Бизнес-маршруты: при AUTH_REQUIRED=true требуют токен (guard no-op в dev)
    protected = [Depends(require_auth)]
    app.include_router(import_routes.router, prefix="/api/v1", dependencies=protected)
    app.include_router(messages.router, prefix="/api/v1", dependencies=protected)
    app.include_router(channels.router, prefix="/api/v1", dependencies=protected)
    app.include_router(analysis.router, prefix="/api/v1", dependencies=protected)
    app.include_router(analytics.router, prefix="/api/v1", dependencies=protected)
    app.include_router(hermes.router, prefix="/api/v1", dependencies=protected)
    app.include_router(agents.router, prefix="/api/v1", dependencies=protected)
    app.include_router(knowledge.router, prefix="/api/v1", dependencies=protected)
    app.include_router(media.router, prefix="/api/v1", dependencies=protected)
    app.include_router(dashboard.router, prefix="/api/v1", dependencies=protected)
    app.include_router(posts.router, prefix="/api/v1", dependencies=protected)
    app.include_router(calendar.router, prefix="/api/v1", dependencies=protected)
    app.include_router(content_plan.router, prefix="/api/v1", dependencies=protected)
    app.include_router(giveaways.router, prefix="/api/v1")
    app.include_router(telegram_bot.router, prefix="/api/v1")
    app.include_router(publishing.router, prefix="/api/v1", dependencies=protected)
    app.include_router(research.router, prefix="/api/v1", dependencies=protected)
    app.include_router(models.router, prefix="/api/v1", dependencies=protected)
    app.include_router(hourly_posts.router, prefix="/api/v1", dependencies=protected)
    app.include_router(users.router, prefix="/api/v1")
    app.include_router(audit.router, prefix="/api/v1")

    @app.get("/", include_in_schema=False)
    async def root() -> dict:
        return {
            "app": settings.app_name,
            "version": __version__,
            "docs": "/docs" if settings.environment != "production" else None,
        }

    return app


app = create_app()
