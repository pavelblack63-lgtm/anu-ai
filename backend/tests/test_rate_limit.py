"""Этап 6: rate limiting для login и дорогих AI-endpoints."""

from __future__ import annotations

import pytest

from app.api import rate_limit as rate_limit_module
from app.api.rate_limit import RateLimiter, reset_rate_limiter
from app.core.config import Settings, get_settings
from app.services.auth import create_owner

BAD_LOGIN = {"email": "nobody@example.com", "password": "wrong-password-123"}


def _forced_settings(**overrides) -> Settings:
    real = get_settings()
    base = {
        "environment": "test",
        "database_url": real.database_url,
        "jwt_secret": real.jwt_secret,
        "rate_limit_enabled": True,
        "rate_limit_login_per_minute": 3,
        "rate_limit_ai_per_minute": 2,
        "rate_limit_trusted_proxies": "",
    }
    base.update(overrides)
    return Settings(**base)


@pytest.fixture
def limiter(monkeypatch):
    """In-process limiter (без Redis) — изолирован на тест."""
    reset_rate_limiter()
    memory_limiter = RateLimiter("")
    monkeypatch.setattr(rate_limit_module, "get_rate_limiter", lambda: memory_limiter)
    yield memory_limiter
    reset_rate_limiter()


def _enable(monkeypatch, **overrides) -> None:
    forced = _forced_settings(**overrides)
    monkeypatch.setattr(rate_limit_module, "get_settings", lambda: forced)


async def test_login_returns_429_after_limit(api_client, monkeypatch, limiter) -> None:
    _enable(monkeypatch, rate_limit_login_per_minute=3)

    for _ in range(3):
        resp = await api_client.post("/api/v1/auth/login", json=BAD_LOGIN)
        assert resp.status_code == 401

    resp = await api_client.post("/api/v1/auth/login", json=BAD_LOGIN)
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1


async def test_login_normal_flow_not_blocked(
    api_client, db_session, monkeypatch, limiter
) -> None:
    _enable(monkeypatch, rate_limit_login_per_minute=10)
    await create_owner(db_session, email="owner@example.com", password="secret123")
    await db_session.commit()

    resp = await api_client.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": "secret123"}
    )

    assert resp.status_code == 200
    assert resp.json()["access_token"]


async def test_ai_endpoint_has_separate_limit(api_client, monkeypatch, limiter) -> None:
    _enable(monkeypatch, rate_limit_ai_per_minute=2, rate_limit_login_per_minute=2)

    for _ in range(2):
        resp = await api_client.post("/api/v1/media/search", json={"query": "платье"})
        assert resp.status_code == 503  # провайдер не настроен, но лимит ещё не исчерпан

    resp = await api_client.post("/api/v1/media/search", json={"query": "платье"})
    assert resp.status_code == 429
    assert "Retry-After" in resp.headers

    # bucket login не исчерпан AI-запросами
    resp = await api_client.post("/api/v1/auth/login", json=BAD_LOGIN)
    assert resp.status_code == 401


async def test_spoofed_forwarded_header_does_not_bypass(
    api_client, monkeypatch, limiter
) -> None:
    _enable(monkeypatch, rate_limit_login_per_minute=1, rate_limit_trusted_proxies="")

    first = await api_client.post(
        "/api/v1/auth/login", json=BAD_LOGIN, headers={"X-Forwarded-For": "198.51.100.1"}
    )
    assert first.status_code == 401

    # Поддельный XFF не меняет ключ: это тот же клиент (прямой peer)
    second = await api_client.post(
        "/api/v1/auth/login", json=BAD_LOGIN, headers={"X-Forwarded-For": "198.51.100.2"}
    )
    assert second.status_code == 429


async def test_trusted_proxy_forwarded_for_is_used(
    api_client, monkeypatch, limiter
) -> None:
    _enable(
        monkeypatch,
        rate_limit_login_per_minute=1,
        rate_limit_trusted_proxies="127.0.0.0/8",
    )

    first = await api_client.post(
        "/api/v1/auth/login", json=BAD_LOGIN, headers={"X-Forwarded-For": "203.0.113.5"}
    )
    assert first.status_code == 401

    # Другой клиент за доверенным прокси — свой bucket
    other = await api_client.post(
        "/api/v1/auth/login", json=BAD_LOGIN, headers={"X-Forwarded-For": "203.0.113.6"}
    )
    assert other.status_code == 401

    again = await api_client.post(
        "/api/v1/auth/login", json=BAD_LOGIN, headers={"X-Forwarded-For": "203.0.113.5"}
    )
    assert again.status_code == 429


async def test_disabled_limiter_allows_all(api_client, monkeypatch, limiter) -> None:
    _enable(monkeypatch, rate_limit_enabled=False, rate_limit_login_per_minute=1)

    for _ in range(5):
        resp = await api_client.post("/api/v1/auth/login", json=BAD_LOGIN)
        assert resp.status_code == 401


async def test_limiter_keys_are_isolated() -> None:
    lim = RateLimiter("")

    assert (await lim.hit("ai", "user:a", limit=2)).allowed
    assert (await lim.hit("ai", "user:a", limit=2)).allowed
    assert not (await lim.hit("ai", "user:a", limit=2)).allowed

    assert (await lim.hit("ai", "user:b", limit=2)).allowed
    assert (await lim.hit("ai", "ip:10.0.0.1", limit=2)).allowed
    assert (await lim.hit("login", "user:a", limit=2)).allowed  # другой bucket


async def test_redis_unavailable_falls_back_to_memory_with_warning(caplog) -> None:
    """Политика: при недоступном Redis защита не отключается молча —
    переходим на in-process счётчик и пишем WARNING в лог."""
    lim = RateLimiter("redis://127.0.0.1:6399/0")

    with caplog.at_level("WARNING", logger="manu.rate_limit"):
        first = await lim.hit("login", "ip:192.0.2.10", limit=1)
        second = await lim.hit("login", "ip:192.0.2.10", limit=1)

    assert first.allowed is True
    assert second.allowed is False
    assert second.retry_after >= 1
    assert any("Redis недоступен" in rec.getMessage() for rec in caplog.records)
    await lim.close()


async def test_window_resets_after_expiry(monkeypatch) -> None:
    """Сценарий F.4 этапа 11: после окна ограничения доступ восстанавливается."""
    from types import SimpleNamespace

    lim = RateLimiter("")
    clock = {"now": 1000.0}
    monkeypatch.setattr(
        rate_limit_module, "time", SimpleNamespace(monotonic=lambda: clock["now"])
    )

    first = await lim.hit("login", "ip:198.51.100.7", limit=1)
    blocked = await lim.hit("login", "ip:198.51.100.7", limit=1)
    assert first.allowed is True
    assert blocked.allowed is False
    assert blocked.retry_after >= 1

    clock["now"] += 61.0
    recovered = await lim.hit("login", "ip:198.51.100.7", limit=1)
    assert recovered.allowed is True
    assert recovered.remaining == 0
