"""Пользователи и роли (только OWNER)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_owner
from app.api.routes.auth_routes import build_user_out
from app.db.session import get_session
from app.domain.models import User
from app.schemas.auth import UserCreate, UserOut
from app.services.auth import create_user, write_audit

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserOut], summary="Список пользователей")
async def list_users(
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> list[UserOut]:
    users = (await session.execute(select(User).order_by(User.created_at))).scalars().all()
    return [await build_user_out(session, user) for user in users]


@router.post(
    "",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    summary="Создать пользователя",
)
async def create_new_user(
    payload: UserCreate,
    owner: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> UserOut:
    try:
        user = await create_user(
            session,
            email=payload.email,
            display_name=payload.display_name,
            password=payload.password,
            role_codes=payload.role_codes,
            telegram_user_id=payload.telegram_user_id,
        )
    except ValueError as exc:
        message = str(exc)
        code = (
            status.HTTP_409_CONFLICT
            if "уже существует" in message
            else status.HTTP_422_UNPROCESSABLE_ENTITY
        )
        raise HTTPException(status_code=code, detail=message) from exc

    await write_audit(
        session,
        action="user_created",
        user_id=owner.id,
        entity="user",
        entity_id=str(user.id),
        detail={"email": user.email, "roles": payload.role_codes},
    )
    await session.commit()
    await session.refresh(user)
    return await build_user_out(session, user)


@router.get("/{user_id}", response_model=UserOut, summary="Пользователь")
async def get_user(
    user_id: uuid.UUID,
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> UserOut:
    user = await session.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")
    return await build_user_out(session, user)
