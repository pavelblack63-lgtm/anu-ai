"""Этап 7: logout отзывает access-токен (jti в denylist до exp)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.core.config import get_settings
from app.core.security import (
    TokenError,
    create_access_token,
    decode_access_token,
    decode_access_token_claims,
)
from app.core.token_revocation import TokenRevocationStore
from app.services.auth import create_owner

PASSWORD = "secret123"


def _login_body(email: str) -> dict:
    return {"email": email, "password": PASSWORD}


async def _owner(db_session):
    owner = await create_owner(db_session, email="owner@example.com", password=PASSWORD)
    await db_session.commit()
    return owner


async def _login(api_client, email: str) -> str:
    resp = await api_client.post("/api/v1/auth/login", json=_login_body(email))
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_token_has_jti_and_expiry() -> None:
    settings = get_settings()
    token, _ = create_access_token(
        uuid.uuid4(), secret=settings.jwt_secret, algorithm=settings.jwt_algorithm
    )

    claims = decode_access_token_claims(token, secret=settings.jwt_secret)

    assert claims.jti is not None and len(claims.jti) >= 16
    assert claims.expires_at > datetime.now(UTC)


async def test_valid_token_works_before_logout(api_client, db_session) -> None:
    await _owner(db_session)
    token = await _login(api_client, "owner@example.com")

    resp = await api_client.get("/api/v1/auth/me", headers=_auth(token))

    assert resp.status_code == 200
    assert resp.json()["email"] == "owner@example.com"


async def test_logout_revokes_token(api_client, db_session) -> None:
    await _owner(db_session)
    token = await _login(api_client, "owner@example.com")
    assert (await api_client.get("/api/v1/auth/me", headers=_auth(token))).status_code == 200

    resp = await api_client.post("/api/v1/auth/logout", headers=_auth(token))
    assert resp.status_code == 204

    after = await api_client.get("/api/v1/auth/me", headers=_auth(token))
    assert after.status_code == 401

    # Токен по-прежнему невалиден при повторном обращении
    again = await api_client.get("/api/v1/auth/me", headers=_auth(token))
    assert again.status_code == 401


async def test_login_again_after_logout_gives_working_token(api_client, db_session) -> None:
    await _owner(db_session)
    first = await _login(api_client, "owner@example.com")
    await api_client.post("/api/v1/auth/logout", headers=_auth(first))

    second = await _login(api_client, "owner@example.com")
    assert second != first

    resp = await api_client.get("/api/v1/auth/me", headers=_auth(second))
    assert resp.status_code == 200


async def test_expired_token_rejected(api_client, db_session) -> None:
    owner = await _owner(db_session)
    settings = get_settings()
    token, _ = create_access_token(
        owner.id,
        secret=settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
        expires_minutes=-1,
    )

    resp = await api_client.get("/api/v1/auth/me", headers=_auth(token))

    assert resp.status_code == 401
    with pytest.raises(TokenError):
        decode_access_token(token, secret=settings.jwt_secret)


async def test_invalid_signature_rejected(api_client, db_session) -> None:
    owner = await _owner(db_session)
    token, _ = create_access_token(
        owner.id,
        secret="another-secret-0123456789abcdefghij",
        algorithm="HS256",
    )

    resp = await api_client.get("/api/v1/auth/me", headers=_auth(token))

    assert resp.status_code == 401


async def test_revocation_store_ttl() -> None:
    store = TokenRevocationStore("")

    await store.revoke("abc123", 60)
    assert await store.is_revoked("abc123") is True
    assert await store.is_revoked("other") is False

    # Истёкший jti удаляется из памяти
    await store.revoke("expired", 1)
    store._memory["expired"] = 0.0  # simulate expiry
    assert await store.is_revoked("expired") is False


async def test_logout_requires_auth(api_client) -> None:
    resp = await api_client.post("/api/v1/auth/logout")
    assert resp.status_code == 401
