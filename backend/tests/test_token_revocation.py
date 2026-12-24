"""Этап 7: logout отзывает access-токен (jti в denylist до exp)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core import token_revocation
from app.core.config import get_settings
from app.core.security import (
    TokenError,
    create_access_token,
    decode_access_token,
    decode_access_token_claims,
)
from app.db.session import get_session_factory
from app.domain.models import RevokedAccessToken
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


async def test_revocation_store_ttl(db_session) -> None:
    now = datetime.now(UTC)
    await token_revocation.revoke(db_session, "db2:current", now + timedelta(minutes=1))
    db_session.add(RevokedAccessToken(jti="db2:expired", expires_at=now - timedelta(minutes=1)))
    await db_session.commit()

    async with get_session_factory()() as other_session:
        assert await token_revocation.is_revoked(other_session, "db2:current")
        assert not await token_revocation.is_revoked(other_session, "db2:expired")
        assert not await token_revocation.is_revoked(other_session, "db2:other")
        await token_revocation.revoke(other_session, "db2:new", now + timedelta(minutes=1))
        await other_session.commit()
        assert await other_session.get(RevokedAccessToken, "db2:expired") is None


async def test_logout_remains_revoked_across_sessions(api_client, db_session) -> None:
    await _owner(db_session)
    token = await _login(api_client, "owner@example.com")
    settings = get_settings()
    claims = decode_access_token_claims(token, secret=settings.jwt_secret)
    assert (await api_client.post("/api/v1/auth/logout", headers=_auth(token))).status_code == 204
    async with get_session_factory()() as other_session:
        row = await other_session.get(RevokedAccessToken, claims.jti)
        assert row is not None and row.expires_at == claims.expires_at
    assert (await api_client.get("/api/v1/auth/me", headers=_auth(token))).status_code == 401


async def test_pre_migration_token_requires_new_login(api_client, db_session) -> None:
    owner = await _owner(db_session)
    settings = get_settings()
    now = datetime.now(UTC)
    legacy = jwt.encode(
        {"sub": str(owner.id), "iat": now, "exp": now + timedelta(hours=1),
         "jti": uuid.uuid4().hex},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    assert (await api_client.get("/api/v1/auth/me", headers=_auth(legacy))).status_code == 401
    new = await _login(api_client, "owner@example.com")
    assert (await api_client.get("/api/v1/auth/me", headers=_auth(new))).status_code == 200


async def test_logout_requires_auth(api_client) -> None:
    resp = await api_client.post("/api/v1/auth/logout")
    assert resp.status_code == 401
