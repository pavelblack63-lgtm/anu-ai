"""Тесты CLI создания OWNER (привязка Telegram ID)."""

from __future__ import annotations

from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.domain.models import User
from app.scripts import create_owner as script
from app.services.auth import create_owner


def _settings(email: str, telegram_id: int) -> Settings:
    real = get_settings()
    return Settings(
        environment="test",
        database_url=real.database_url,
        jwt_secret=real.jwt_secret,
        owner_email=email,
        owner_password="secret123",
        owner_telegram_id=telegram_id,
    )


async def test_create_owner_script_binds_telegram_id(db_session, monkeypatch) -> None:
    email = "owner-script-existing@example.com"
    user = await create_owner(db_session, email=email, password="secret123")
    await db_session.commit()

    monkeypatch.setattr(script, "get_settings", lambda: _settings(email, 123456789))

    assert await script._run() == 0
    await db_session.refresh(user)
    assert user.telegram_user_id == 123456789


async def test_create_owner_script_creates_with_telegram_id(db_session, monkeypatch) -> None:
    email = "owner-script-new@example.com"
    monkeypatch.setattr(script, "get_settings", lambda: _settings(email, 123456790))

    assert await script._run() == 0

    user = await db_session.scalar(select(User).where(User.email == email))
    assert user is not None
    assert user.telegram_user_id == 123456790
