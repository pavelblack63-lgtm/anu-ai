"""Сервис аутентификации, пользователей и аудита (Этап 2)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password, verify_password
from app.domain.models import AuditLog, Role, User, UserRole

ROLE_CODES = ("OWNER", "EDITOR", "VIEWER")
ROLE_NAMES = {
    "OWNER": "Владелец",
    "EDITOR": "Редактор",
    "VIEWER": "Наблюдатель",
}


async def ensure_roles(session: AsyncSession) -> dict[str, Role]:
    """Идемпотентно создаёт базовые роли."""
    existing = list((await session.execute(select(Role))).scalars().all())
    by_code = {r.code: r for r in existing}
    created = False
    for code in ROLE_CODES:
        if code not in by_code:
            role = Role(code=code, name=ROLE_NAMES[code])
            session.add(role)
            by_code[code] = role
            created = True
    if created:
        await session.flush()
    return by_code


async def get_user_roles(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    rows = await session.execute(
        select(Role.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user_id)
    )
    return sorted(rows.scalars().all())


async def authenticate(session: AsyncSession, email: str, password: str) -> User | None:
    """Проверяет email/пароль. Возвращает активного пользователя или None."""
    user = await session.scalar(select(User).where(User.email == email.lower()))
    if user is None or not user.is_active or not user.password_hash:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


async def create_user(
    session: AsyncSession,
    *,
    email: str,
    display_name: str,
    password: str,
    role_codes: list[str] | None = None,
    telegram_user_id: int | None = None,
) -> User:
    """Создаёт пользователя с ролями (идемпотентности по email нет — 409 выше)."""
    normalized = email.strip().lower()
    existing = await session.scalar(select(User).where(User.email == normalized))
    if existing is not None:
        raise ValueError(f"Пользователь с email {normalized!r} уже существует")

    roles = await ensure_roles(session)
    codes = role_codes or ["VIEWER"]
    unknown = [code for code in codes if code not in roles]
    if unknown:
        raise ValueError(f"Неизвестные роли: {', '.join(unknown)}")

    user = User(
        email=normalized,
        display_name=display_name.strip() or normalized,
        password_hash=hash_password(password),
        telegram_user_id=telegram_user_id,
    )
    session.add(user)
    await session.flush()

    for code in codes:
        session.add(UserRole(user_id=user.id, role_id=roles[code].id))
    await session.flush()
    return user


async def create_owner(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    display_name: str = "MANU Owner",
    telegram_user_id: int | None = None,
) -> User:
    """Создаёт владельца (единственная роль с правом согласования)."""
    return await create_user(
        session,
        email=email,
        display_name=display_name,
        password=password,
        role_codes=["OWNER"],
        telegram_user_id=telegram_user_id,
    )


async def write_audit(
    session: AsyncSession,
    *,
    action: str,
    user_id: uuid.UUID | None = None,
    entity: str | None = None,
    entity_id: str | None = None,
    detail: dict | None = None,
    ip: str | None = None,
) -> AuditLog:
    """Пишет запись аудита. Пароли и токены сюда не передаются."""
    entry = AuditLog(
        user_id=user_id,
        action=action,
        entity=entity,
        entity_id=entity_id,
        detail=detail,
        ip=ip,
    )
    session.add(entry)
    await session.flush()
    return entry


async def list_audit_logs(
    session: AsyncSession, *, limit: int = 50, offset: int = 0
) -> list[AuditLog]:
    rows = await session.execute(
        select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
    )
    return list(rows.scalars().all())
