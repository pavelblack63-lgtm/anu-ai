"""Аутентификация: вход, текущий пользователь, выход (Этап 2)."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.rate_limit import rate_limit_login
from app.core import token_revocation
from app.core.config import get_settings
from app.core.security import (
    SecurityConfigError,
    TokenError,
    create_access_token,
    decode_access_token_claims,
)
from app.db.session import get_session
from app.domain.models import User
from app.schemas.auth import LoginRequest, TokenOut, UserOut
from app.services.auth import (
    authenticate,
    get_user_roles,
    write_audit,
)

router = APIRouter(prefix="/auth", tags=["auth"])


async def build_user_out(session: AsyncSession, user: User) -> UserOut:
    roles = await get_user_roles(session, user.id)
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_active=user.is_active,
        telegram_user_id=user.telegram_user_id,
        roles=roles,
        created_at=user.created_at,
    )


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post(
    "/login",
    response_model=TokenOut,
    summary="Вход",
    dependencies=[Depends(rate_limit_login)],
)
async def login(
    payload: LoginRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> TokenOut:
    ip = _client_ip(request)
    user = await authenticate(session, payload.email, payload.password)
    if user is None:
        await write_audit(
            session,
            action="login_failed",
            detail={"email": payload.email.strip().lower()},
            ip=ip,
        )
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный email или пароль",
            headers={"WWW-Authenticate": "Bearer"},
        )

    settings = get_settings()
    try:
        token, expires_in = create_access_token(
            user.id,
            secret=settings.jwt_secret,
            algorithm=settings.jwt_algorithm,
            expires_minutes=settings.access_token_expire_minutes,
        )
    except SecurityConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JWT_SECRET не настроен",
        ) from exc

    await write_audit(session, action="login_success", user_id=user.id, ip=ip)
    await session.commit()
    return TokenOut(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=UserOut, summary="Текущий пользователь")
async def me(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> UserOut:
    return await build_user_out(session, user)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Выход",
)
async def logout(
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Выход: отзываем текущий токен (jti в denylist до exp) и пишем аудит."""
    settings = get_settings()
    header = request.headers.get("authorization", "")
    raw_token = header.split(" ", 1)[1].strip() if header.lower().startswith("bearer ") else ""
    if raw_token and settings.jwt_secret:
        try:
            claims = decode_access_token_claims(
                raw_token, secret=settings.jwt_secret, algorithm=settings.jwt_algorithm
            )
        except (TokenError, SecurityConfigError):
            claims = None
        if claims is not None and claims.jti:
            ttl = int((claims.expires_at - datetime.now(UTC)).total_seconds())
            await token_revocation.get_token_revocation().revoke(claims.jti, ttl)

    await write_audit(session, action="logout", user_id=user.id, ip=_client_ip(request))
    await session.commit()
