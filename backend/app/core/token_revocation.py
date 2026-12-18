"""Отзыв access-токенов после logout (Этап 7).

При logout jti токена попадает в denylist до истечения его срока:
    revoked:jti:<jti>   TTL = exp - now

Сам JWT не сохраняется — только его случайный идентификатор jti.
Хранилище — Redis (общий для процессов API). При недоступном Redis
используется in-process набор с истечением + WARNING в лог: защита не
отключается молча (при одном процессе API поведение эквивалентно).
"""

from __future__ import annotations

import logging
import time

logger = logging.getLogger("manu.token_revocation")

KEY_PREFIX = "revoked:jti:"


class TokenRevocationStore:
    """Denylist jti: Redis с TTL, при недоступности — память процесса."""

    def __init__(self, redis_url: str) -> None:
        self._redis_url = (redis_url or "").strip()
        self._client = None
        self._memory: dict[str, float] = {}

    def _redis(self):
        if not self._redis_url:
            raise RuntimeError("redis_url не задан")
        if self._client is None:
            from redis.asyncio import Redis

            self._client = Redis.from_url(
                self._redis_url,
                socket_timeout=1.0,
                socket_connect_timeout=1.0,
                decode_responses=True,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            finally:
                self._client = None

    async def revoke(self, jti: str, ttl_seconds: int) -> None:
        ttl = max(int(ttl_seconds), 1)
        key = KEY_PREFIX + jti
        if self._redis_url:
            try:
                await self._redis().set(key, "1", ex=ttl)
                return
            except Exception as exc:
                logger.warning(
                    "token_revocation: Redis недоступен (%s) — in-process denylist", exc
                )
        self._memory[jti] = time.monotonic() + ttl

    async def is_revoked(self, jti: str) -> bool:
        if self._redis_url:
            try:
                return bool(await self._redis().exists(KEY_PREFIX + jti))
            except Exception as exc:
                logger.warning(
                    "token_revocation: Redis недоступен (%s) — in-process denylist", exc
                )
        expires_at = self._memory.get(jti)
        if expires_at is None:
            return False
        if time.monotonic() >= expires_at:
            self._memory.pop(jti, None)
            return False
        return True


_store: TokenRevocationStore | None = None


def get_token_revocation() -> TokenRevocationStore:
    global _store
    if _store is None:
        from app.core.config import get_settings

        _store = TokenRevocationStore(get_settings().redis_url)
    return _store


def reset_token_revocation() -> None:
    """Сбросить singleton (тесты)."""
    global _store
    _store = None
