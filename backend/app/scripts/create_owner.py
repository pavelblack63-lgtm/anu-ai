"""Создание владельца (OWNER) из переменных окружения.

Запуск (из каталога backend, после `alembic upgrade head`):

    OWNER_EMAIL=owner@example.com \
    OWNER_PASSWORD='надёжный-пароль' \
    OWNER_DISPLAY_NAME='Екатерина MANU' \
    OWNER_TELEGRAM_ID=123456789 \
    ../.venv/bin/python -m app.scripts.create_owner

Скрипт идемпотентен по email: повторный запуск не создаёт дубль и
привязывает `OWNER_TELEGRAM_ID` к существующему профилю.
Пароль нигде не логируется.
"""

from __future__ import annotations

import asyncio
import sys

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import dispose_engine, get_session_factory
from app.domain.models import Role, User, UserRole
from app.services.auth import create_owner, ensure_roles


async def _run() -> int:
    settings = get_settings()
    email = (settings.owner_email or "").strip().lower()
    password = settings.owner_password or ""
    display_name = settings.owner_display_name or "MANU Owner"
    telegram_id = settings.owner_telegram_id

    if not email or not password:
        print(
            "Задайте OWNER_EMAIL и OWNER_PASSWORD (и при необходимости OWNER_DISPLAY_NAME).",
            file=sys.stderr,
        )
        return 2

    async with get_session_factory()() as session:
        existing = await session.scalar(select(User).where(User.email == email))
        if existing is not None:
            telegram_updated = False
            if telegram_id is not None and existing.telegram_user_id != telegram_id:
                conflict = await session.scalar(
                    select(User).where(
                        User.telegram_user_id == telegram_id,
                        User.id != existing.id,
                    )
                )
                if conflict is not None:
                    print(
                        f"Telegram ID {telegram_id} уже привязан к {conflict.email}.",
                        file=sys.stderr,
                    )
                    return 3
                existing.telegram_user_id = telegram_id
                telegram_updated = True

            roles = (
                (
                    await session.execute(
                        select(Role.code)
                        .join(UserRole, UserRole.role_id == Role.id)
                        .where(UserRole.user_id == existing.id)
                    )
                )
                .scalars()
                .all()
            )
            role_added = "OWNER" not in roles
            if role_added:
                roles_by_code = await ensure_roles(session)
                session.add(UserRole(user_id=existing.id, role_id=roles_by_code["OWNER"].id))

            if role_added or telegram_updated:
                await session.commit()
                changes = []
                if role_added:
                    changes.append("роль OWNER")
                if telegram_updated:
                    changes.append("Telegram ID")
                print(f"OWNER {email}: обновлено ({', '.join(changes)}).")
            else:
                print(f"OWNER {email} уже существует — изменений нет.")
            return 0

        await ensure_roles(session)
        user = await create_owner(
            session,
            email=email,
            password=password,
            display_name=display_name,
            telegram_user_id=telegram_id,
        )
        await session.commit()
        print(f"Создан OWNER: {user.email} (id={user.id}).")
        return 0


def main() -> None:
    async def _main() -> int:
        try:
            return await _run()
        finally:
            await dispose_engine()

    code = asyncio.run(_main())
    raise SystemExit(code)


if __name__ == "__main__":
    main()
