"""Этап 4: диагностические endpoints доступны только OWNER.

`/api/v1/telegram/status` и `/api/v1/publishing/status` раскрывают Telegram ID
владельца, hint токена, канал и dashboard URL, поэтому закрыты `require_owner`.
"""

from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import User
from app.services.auth import create_owner, create_user

DIAGNOSTIC_PATHS = [
    "/api/v1/telegram/status",
    "/api/v1/publishing/status",
]


def _auth(user: User) -> dict[str, str]:
    settings = get_settings()
    token, _ = create_access_token(
        user.id,
        secret=settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
        expires_minutes=30,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("path", DIAGNOSTIC_PATHS)
async def test_diagnostic_endpoint_anonymous_is_401(api_client, path: str) -> None:
    resp = await api_client.get(path)

    assert resp.status_code == 401


@pytest.mark.parametrize("path", DIAGNOSTIC_PATHS)
async def test_diagnostic_endpoint_non_owner_is_403(
    api_client, db_session, path: str
) -> None:
    editor = await create_user(
        db_session,
        email="editor@example.com",
        display_name="Editor",
        password="secret123",
        role_codes=["EDITOR"],
    )
    await db_session.commit()

    resp = await api_client.get(path, headers=_auth(editor))

    assert resp.status_code == 403


@pytest.mark.parametrize("path", DIAGNOSTIC_PATHS)
async def test_diagnostic_endpoint_owner_is_200(
    api_client, db_session, path: str
) -> None:
    owner = await create_owner(db_session, email="owner@example.com", password="secret123")
    await db_session.commit()

    resp = await api_client.get(path, headers=_auth(owner))

    assert resp.status_code == 200
    assert isinstance(resp.json(), dict)


async def test_status_bodies_have_hints_only_no_full_tokens(
    api_client, db_session
) -> None:
    owner = await create_owner(db_session, email="owner@example.com", password="secret123")
    await db_session.commit()
    headers = _auth(owner)

    telegram = (await api_client.get("/api/v1/telegram/status", headers=headers)).json()
    assert "bot_token" not in telegram
    assert "bot_token_hint" in telegram

    publishing = (await api_client.get("/api/v1/publishing/status", headers=headers)).json()
    assert "token" not in publishing
    assert "token_hint" in publishing
