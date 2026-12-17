"""Асинхронный engine и сессии SQLAlchemy."""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.db.base import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    """Лениво создаёт engine."""
    global _engine
    if _engine is None:
        settings = get_settings()
        # Disable pool_pre_ping for asyncpg to avoid greenlet issues in prefork workers
        # pool_pre_ping uses async ping which requires greenlet context
        _engine = create_async_engine(
            settings.database_url,
            echo=settings.debug,
            pool_pre_ping=False,
            pool_size=5,
            max_overflow=10,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Лениво создаёт фабрику сессий."""
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            get_engine(),
            expire_on_commit=False,
            class_=AsyncSession,
        )
    return _session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI-зависимость: сессия на запрос."""
    async with get_session_factory()() as session:
        yield session


async def init_models() -> None:
    """Создаёт таблицы (для разработки и тестов).

    В production используется Alembic: `alembic upgrade head`.
    """
    # Импорт регистрирует модели в Base.metadata — без него create_all пуст.
    from app.domain import models  # noqa: F401

    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def dispose_engine() -> None:
    """Закрывает engine (при остановке приложения/тестов)."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None


def has_active_engine() -> bool:
    """Создан ли engine (используется тестами для условной очистки)."""
    return _engine is not None
