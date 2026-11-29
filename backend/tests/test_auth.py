"""Тесты аутентификации, RBAC и аудита (Этап 2)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

import app.api.deps as deps
from app.core.config import Settings, get_settings
from app.core.security import (
    SecurityConfigError,
    TokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.domain.models import AuditLog, User
from app.services.auth import create_owner, create_user

# =====================================================================
# Unit: пароли и JWT
# =====================================================================


def test_password_hash_roundtrip() -> None:
    hashed = hash_password("secret123")
    assert hashed != "secret123"
    assert hashed.startswith("$argon2")
    assert verify_password("secret123", hashed) is True
    assert verify_password("wrong", hashed) is False


def test_jwt_roundtrip() -> None:
    user_id = uuid.uuid4()
    secret = "unit-test-secret-0123456789abcdefghij"
    token, expires_in = create_access_token(user_id, secret=secret, expires_minutes=5)
    assert expires_in > 0
    assert decode_access_token(token, secret=secret) == user_id


def test_jwt_wrong_secret_rejected() -> None:
    token, _ = create_access_token(uuid.uuid4(), secret="first-secret-0123456789abcdefghij")
    with pytest.raises(TokenError):
        decode_access_token(token, secret="second-secret-0123456789abcdefghij")


def test_jwt_without_secret_fails_closed() -> None:
    with pytest.raises(SecurityConfigError):
        create_access_token(uuid.uuid4(), secret="")
    with pytest.raises(SecurityConfigError):
        decode_access_token("token", secret="")


# =====================================================================
# Помощники
# =====================================================================


async def _owner(db_session, email: str = "owner@example.com"):
    user = await create_owner(db_session, email=email, password="secret123")
    await db_session.commit()
    settings = get_settings()
    token, _ = create_access_token(
        user.id,
        secret=settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
        expires_minutes=30,
    )
    return user, token


async def _editor(db_session):
    user = await create_user(
        db_session,
        email="editor@example.com",
        display_name="Editor",
        password="secret123",
        role_codes=["EDITOR"],
    )
    await db_session.commit()
    settings = get_settings()
    token, _ = create_access_token(
        user.id,
        secret=settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
        expires_minutes=30,
    )
    return user, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# =====================================================================
# Логин / me / аудит
# =====================================================================


async def test_login_me_and_audit(db_session, api_client) -> None:
    await _owner(db_session)

    resp = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "secret123"},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]

    resp = await api_client.get("/api/v1/auth/me", headers=_auth(token))
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == "owner@example.com"
    assert body["roles"] == ["OWNER"]

    count = await db_session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "login_success")
    )
    assert count == 1


async def test_login_wrong_password_is_audited(db_session, api_client) -> None:
    await _owner(db_session)

    resp = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "wrong"},
    )
    assert resp.status_code == 401

    count = await db_session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "login_failed")
    )
    assert count == 1
    entry = await db_session.scalar(select(AuditLog))
    assert "wrong" not in str(entry.detail)  # пароль не пишется


async def test_me_requires_token(api_client) -> None:
    resp = await api_client.get("/api/v1/auth/me")
    assert resp.status_code == 401


# =====================================================================
# RBAC
# =====================================================================


async def test_users_owner_only(db_session, api_client) -> None:
    _, owner_token = await _owner(db_session)
    _, editor_token = await _editor(db_session)

    resp = await api_client.get("/api/v1/users", headers=_auth(editor_token))
    assert resp.status_code == 403

    resp = await api_client.get("/api/v1/users", headers=_auth(owner_token))
    assert resp.status_code == 200
    assert len(resp.json()) == 2


async def test_owner_creates_user_and_duplicate_conflict(db_session, api_client) -> None:
    _, token = await _owner(db_session)

    payload = {
        "email": "viewer@example.com",
        "display_name": "Viewer",
        "password": "secret123",
        "role_codes": ["VIEWER"],
    }
    resp = await api_client.post("/api/v1/users", json=payload, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    assert resp.json()["roles"] == ["VIEWER"]

    resp = await api_client.post("/api/v1/users", json=payload, headers=_auth(token))
    assert resp.status_code == 409

    count = await db_session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "user_created")
    )
    assert count == 1


async def test_unknown_role_rejected(db_session, api_client) -> None:
    _, token = await _owner(db_session)
    resp = await api_client.post(
        "/api/v1/users",
        json={
            "email": "x@example.com",
            "display_name": "X",
            "password": "secret123",
            "role_codes": ["SUPERUSER"],
        },
        headers=_auth(token),
    )
    assert resp.status_code == 422


# =====================================================================
# Глобальный guard при AUTH_REQUIRED=true
# =====================================================================


async def test_auth_required_guard(db_session, api_client, monkeypatch) -> None:
    _, token = await _owner(db_session)
    real = get_settings()
    forced = Settings(
        environment="test",
        database_url=real.database_url,
        jwt_secret=real.jwt_secret,
        jwt_algorithm=real.jwt_algorithm,
        auth_required=True,
    )
    monkeypatch.setattr(deps, "get_settings", lambda: forced)
    monkeypatch.setattr("app.api.routes.settings_routes.get_settings", lambda: forced)

    # Без токена бизнес-эндпоинт закрыт
    resp = await api_client.get("/api/v1/messages")
    assert resp.status_code == 401

    # С токеном — доступен
    resp = await api_client.get("/api/v1/messages", headers=_auth(token))
    assert resp.status_code == 200

    # Health остаётся публичным
    resp = await api_client.get("/api/v1/health")
    assert resp.status_code == 200

    # Публичные настройки тоже
    resp = await api_client.get("/api/v1/settings/public")
    assert resp.status_code == 200
    assert resp.json()["auth_required"] is True


async def test_invalid_token_rejected(api_client) -> None:
    resp = await api_client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-token"})
    assert resp.status_code == 401


async def test_inactive_user_rejected(db_session, api_client) -> None:
    from sqlalchemy import update

    user, token = await _owner(db_session)
    await db_session.execute(update(User).where(User.id == user.id).values(is_active=False))
    await db_session.commit()

    resp = await api_client.get("/api/v1/auth/me", headers=_auth(token))
    assert resp.status_code == 401
