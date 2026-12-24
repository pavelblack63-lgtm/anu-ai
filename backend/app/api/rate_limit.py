"""Rate limiting для login и дорогих AI-endpoints (Этап 6).

Счётчики — в Redis (общий для всех процессов API). Ключ окна:

    rl:<bucket>:<subject>   TTL = окно (60 с)

Политика при недоступном Redis: защита НЕ выключается молча — счётчик
переходит в память процесса (in-process) и в лог пишется WARNING. Так
превышение лимита по-прежнему ограничивается (в пределах процесса), а
деградация видна в логах.

X-Forwarded-For принимается только от доверенных прокси
(`RATE_LIMIT_TRUSTED_PROXIES`): поддельный заголовок от обычного клиента
не меняет ключ ограничения.
"""

from __future__ import annotations

import ipaddress
import logging
import time
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status

from app.api.deps import require_auth
from app.core.config import get_settings
from app.domain.models import User

logger = logging.getLogger("manu.rate_limit")

WINDOW_SECONDS = 60


@dataclass
class RateLimitDecision:
    allowed: bool
    remaining: int = 0
    retry_after: int = 0


def _trusted_networks(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """Список доверенных прокси: IP или CIDR (CSV). Некорректные значения игнорируются."""
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            logger.warning("rate_limit: некорректный адрес доверенного прокси %r — игнорирую", item)
    return networks


def _is_trusted(peer: str, networks: list) -> bool:
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return any(address in network for network in networks)


def client_ip(request: Request, trusted_networks: list) -> str:
    """IP клиента с учётом X-Forwarded-For ТОЛЬКО от доверенного прокси."""
    peer = request.client.host if request.client else "unknown"
    if _is_trusted(peer, trusted_networks):
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
    return peer


class RateLimiter:
    """Fixed-window счётчик: Redis, при недоступности — память процесса."""

    def __init__(self, redis_url: str) -> None:
        self._redis_url = (redis_url or "").strip()
        self._client = None
        self._memory: dict[str, tuple[float, int]] = {}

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

    async def hit(
        self,
        bucket: str,
        subject: str,
        *,
        limit: int,
        window_seconds: int = WINDOW_SECONDS,
    ) -> RateLimitDecision:
        key = f"rl:{bucket}:{subject}"
        if not self._redis_url:
            # Явный in-process режим (тесты / без Redis в конфигурации)
            count, ttl = self._hit_memory(key, window_seconds)
        else:
            try:
                count, ttl = await self._hit_redis(key, window_seconds)
            except Exception as exc:  # Redis недоступен → in-process fallback
                logger.warning(
                    "rate_limit: Redis недоступен (%s) — in-process fallback для %s", exc, key
                )
                count, ttl = self._hit_memory(key, window_seconds)
        if count > limit:
            return RateLimitDecision(allowed=False, remaining=0, retry_after=max(ttl, 1))
        return RateLimitDecision(allowed=True, remaining=max(limit - count, 0))

    async def _hit_redis(self, key: str, window_seconds: int) -> tuple[int, int]:
        client = self._redis()
        pipe = client.pipeline()
        pipe.incr(key)
        pipe.expire(key, window_seconds, nx=True)
        pipe.ttl(key)
        count, _, ttl = await pipe.execute()
        ttl = int(ttl) if ttl and int(ttl) > 0 else window_seconds
        return int(count), ttl

    def _hit_memory(self, key: str, window_seconds: int) -> tuple[int, int]:
        now = time.monotonic()
        reset_at, count = self._memory.get(key, (now + window_seconds, 0))
        if now >= reset_at:
            reset_at, count = now + window_seconds, 0
        count += 1
        self._memory[key] = (reset_at, count)
        return count, max(int(reset_at - now), 1)


_limiter: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = RateLimiter(get_settings().redis_url)
    return _limiter


def reset_rate_limiter() -> None:
    """Сбросить singleton (тесты / смена настроек Redis)."""
    global _limiter
    _limiter = None


def _too_many(retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Слишком много запросов — повторите позже",
        headers={"Retry-After": str(retry_after)},
    )


async def rate_limit_login(request: Request) -> None:
    """Лимит на ошибки входа: per-IP, отдельный bucket `login`."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    ip = client_ip(request, _trusted_networks(settings.rate_limit_trusted_proxies))
    decision = await get_rate_limiter().hit(
        "login",
        f"ip:{ip}",
        limit=settings.rate_limit_login_per_minute,
        window_seconds=WINDOW_SECONDS,
    )
    if not decision.allowed:
        raise _too_many(decision.retry_after)


async def check_ai_rate_limit(subject: str) -> RateLimitDecision:
    """Shared admission limit for HTTP and durable revision jobs (including Telegram)."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return RateLimitDecision(allowed=True)
    return await get_rate_limiter().hit(
        "ai", subject, limit=settings.rate_limit_ai_per_minute, window_seconds=WINDOW_SECONDS
    )


async def rate_limit_ai(
    request: Request,
    user: User | None = Depends(require_auth),
) -> None:
    """Лимит на дорогие AI-endpoints: per-user (или per-IP без токена), bucket `ai`."""
    settings = get_settings()
    ip = client_ip(request, _trusted_networks(settings.rate_limit_trusted_proxies))
    subject = f"user:{user.id}" if user is not None else f"ip:{ip}"
    decision = await check_ai_rate_limit(subject)
    if not decision.allowed:
        raise _too_many(decision.retry_after)
