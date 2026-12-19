"""Общие фикстуры тестов MANU AI.

Окружение тестов:
  * отдельная база `manu_test` (не трогает разработческие данные);
  * PostgreSQL поднимается встраиваемым `embedded-postgres` без root/Docker;
  * `DATABASE_URL` выставляется ДО импорта модулей приложения.

`asyncio_mode = "auto"` задан в pyproject.toml.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator

import pytest

from tests.paths import PGDATA, TEST_DB

# --- Окружение до импорта приложения ------------------------------------
os.environ["ENVIRONMENT"] = "test"
os.environ["DATABASE_URL"] = "postgresql+asyncpg://postgres@/manu_test?host=/tmp/manu-pgdata"
# Тестовый SECRET_KEY для шифрования настроек (Fernet выводится из SECRET_KEY);
# в CI .env отсутствует, без значения падают тесты app_settings/model_configs.
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-settings-not-for-prod-0123456789")
# Секрет для тестовых JWT (не production), достаточной длины для HS256
os.environ.setdefault("JWT_SECRET", "test-secret-not-for-production-0123456789abcdef")
os.environ.setdefault("AUTH_REQUIRED", "false")
# В общих тестах rate limiting выключен; он проверяется отдельно (test_rate_limit.py)
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")


# =====================================================================
# Синхронная настройка БД (вызывается вне event loop → asyncio.run безопасен)
# =====================================================================


async def _start_postgres() -> None:
    """Поднимает встраиваемый PostgreSQL, если он ещё не запущен."""
    import embedded_postgres as ep

    server = ep.PostgresServer(PGDATA, cleanup_mode=None)
    server.ensure_pgdata_inited()
    server.ensure_postgres_running()


async def _create_test_database() -> None:
    """Создаёт базу manu_test, если её нет."""
    import asyncpg

    admin = await asyncpg.connect(user="postgres", database="postgres", host=str(PGDATA))
    try:
        exists = await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", TEST_DB)
        if not exists:
            await admin.execute(f'CREATE DATABASE "{TEST_DB}"')
    finally:
        await admin.close()

    # pgvector нужен для knowledge_chunks.embedding: create_all не включает
    # расширение (в production его создаёт миграция).
    target = await asyncpg.connect(user="postgres", database=TEST_DB, host=str(PGDATA))
    try:
        await target.execute("CREATE EXTENSION IF NOT EXISTS vector")
    finally:
        await target.close()


async def _create_schema() -> None:
    """Создаёт таблицы по моделям (эквивалент alembic upgrade head в тестах)."""
    from app.db.session import dispose_engine, init_models

    await init_models()
    await dispose_engine()


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    """Сессионная подготовка PostgreSQL и схемы."""

    async def _setup() -> None:
        await _start_postgres()
        await _create_test_database()
        await _create_schema()

    asyncio.run(_setup())
    yield


@pytest.fixture(autouse=True)
async def _engine_cleanup() -> AsyncIterator[None]:
    """Очищает данные и сбрасывает engine после каждого теста.

    Каждый async-тест живёт в своём event loop, а соединения SQLAlchemy
    привязаны к циклу, в котором были созданы. Без сброса следующий тест
    получил бы осиротевшие соединения.

    Таблицы очищаются, чтобы тесты были независимы друг от друга.
    """
    yield

    from app.db import session as db_session
    from app.db.session import dispose_engine, has_active_engine

    if has_active_engine():
        from sqlalchemy import delete

        from app.domain.models import (
            Approval,
            AppSetting,
            AudienceSegment,
            AuditLog,
            BrandVoiceExample,
            BrandVoiceProfile,
            Channel,
            ContentIdea,
            ContentPlanItem,
            ImportBatch,
            ImportedMessage,
            KnowledgeChunk,
            KnowledgeDocument,
            MediaAsset,
            MessageTheme,
            ModelCall,
            ModelConfig,
            NotificationOutbox,
            Post,
            PostRevision,
            PostVersion,
            PublishJob,
            ResearchClaim,
            ResearchSource,
            RevokedAccessToken,
            Role,
            Rubric,
            TelegramApprovalMessage,
            User,
            UserRole,
        )

        async with db_session.get_session_factory()() as s:
            for model in (
                AppSetting,
                RevokedAccessToken,
                ResearchClaim,
                ResearchSource,
                PublishJob,
                TelegramApprovalMessage,
                Approval,
                PostRevision,
                PostVersion,
                Post,
                AuditLog,
                MediaAsset,
                MessageTheme,
                ModelCall,
                NotificationOutbox,
                ModelConfig,
                BrandVoiceExample,
                BrandVoiceProfile,
                ContentIdea,
                ContentPlanItem,
                KnowledgeChunk,
                KnowledgeDocument,
                ImportedMessage,
                ImportBatch,
                Channel,
                UserRole,
                User,
                Role,
                Rubric,
                AudienceSegment,
            ):
                await s.execute(delete(model))
            await s.commit()

    await dispose_engine()


@pytest.fixture(autouse=True)
def _no_legacy_redis(monkeypatch):
    """Для отзыва проверяем реальный PostgreSQL, не подключаем внешний Redis."""
    from unittest.mock import AsyncMock

    from app.core import token_revocation

    legacy_lookup = token_revocation._legacy_is_revoked
    monkeypatch.setattr(token_revocation, "_legacy_is_revoked", AsyncMock(return_value=False))
    return legacy_lookup


@pytest.fixture
async def db_session() -> AsyncIterator:
    """Сессия SQLAlchemy на время одного теста."""
    from app.db.session import get_session_factory

    async with get_session_factory()() as session:
        yield session
        await session.rollback()


@pytest.fixture
async def api_client() -> AsyncIterator:
    """HTTP-клиент поверх ASGI-приложения (без lifespan, таблицы уже есть)."""
    import httpx
    from httpx import ASGITransport

    from app.main import app

    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client
