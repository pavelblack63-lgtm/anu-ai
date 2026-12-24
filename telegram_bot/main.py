"""MANU Telegram Approval Bot (Этап 8, §6.11).

Отдельный процесс: long polling Telegram Bot API и передача callback-кнопок
в `ApprovalBotService` (та же логика, что и у вебхука в backend).

Почему polling, а не webhook: процесс не требует публичного HTTPS и работает
внутри `manu_internal`-сети. Для webhook-режима backend уже имеет
`POST /api/v1/telegram/webhook` (§6.11) — оба пути используют один сервис.

Требования окружения:
    TELEGRAM_BOT_TOKEN      — токен бота согласования (НЕ токен публикации)
    TELEGRAM_OWNER_USER_ID  — Telegram ID владельца; без него бот не стартует
    DATABASE_URL            — та же БД, что у backend
"""

from __future__ import annotations

import asyncio
import logging
import sys

from app.adapters.errors import AdapterError
from app.adapters.telegram.http_bot import HttpTelegramBot
from app.core.config import get_settings
from app.db.session import dispose_engine, get_session_factory
from app.domain.models import User
from app.services.app_settings import AppSettingsService
from app.services.approval_bot import ApprovalBotService
from app.services.auth import get_user_roles
from sqlalchemy import select

logger = logging.getLogger("manu.telegram_bot")

POLL_TIMEOUT_SECONDS = 25
BACKOFF_SECONDS = 5


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )


async def _allowed_users() -> dict[int, set[str]]:
    """Telegram ID → роли для активных пользователей, привязанных к Telegram."""
    async with get_session_factory()() as session:
        users = (
            await session.scalars(
                select(User).where(
                    User.is_active.is_(True), User.telegram_user_id.is_not(None)
                )
            )
        ).all()
        return {
            int(user.telegram_user_id): set(await get_user_roles(session, user.id))
            for user in users
            if user.telegram_user_id is not None
        }


async def _handle_message(
    bot: HttpTelegramBot,
    update: dict,
    owner_id: int,
    dashboard_url: str,
    allowed: dict[int, set[str]] | None = None,
) -> bool:
    """Ответ на /start и /help. Возвращает True, если сообщение обработано
    как команда (тогда текстовый комментарий к доработке не ищем)."""
    message = update.get("message")
    if not isinstance(message, dict):
        return False
    text = str(message.get("text") or "")
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return False
    from_id = (message.get("from") or {}).get("id")

    if not text.startswith("/"):
        return False

    allowlist = set(allowed or {})
    allowlist.add(owner_id)
    if from_id not in allowlist:
        # §6.11: посторонний не получает ни согласования, ни деталей
        await bot.send_message(chat_id, "Доступ только для участников редакции.")
        return True

    if text.startswith(("/start", "/help")):
        await bot.send_message(
            chat_id,
            "MANU AI — бот согласования публикаций.\n\n"
            "Сюда приходят материалы на согласование с кнопками "
            "«Одобрить», «Отклонить», «На доработку».\n\n"
            "Нажали «На доработку»? Пришлите следующим сообщением, что исправить — "
            "комментарий прикрепится к запросу на доработку.\n\n"
            f"Dashboard: {dashboard_url}",
        )
    return True


async def run() -> None:
    settings = get_settings()
    _configure_logging(settings.log_level)

    # Настройки берём из БД (страница /settings), затем из .env — как backend
    async with get_session_factory()() as session:
        resolved = await AppSettingsService(session).telegram()

    if not resolved.bot_token:
        raise SystemExit(
            "Токен бота не настроен — задайте его в Настройках → Telegram-бот или в .env"
        )
    if resolved.owner_user_id is None:
        # §6.11: без ID владельца любое согласование небезопасно
        raise SystemExit(
            "ID владельца не настроен — согласование запрещено (§6.11). "
            "Укажите Telegram ID в Настройках → Telegram-бот"
        )

    owner_id = resolved.owner_user_id
    dashboard_url = resolved.dashboard_url or settings.telegram_dashboard_url

    # Таймаут клиента должен быть больше long-poll таймаута
    bot = HttpTelegramBot(resolved.bot_token, timeout=POLL_TIMEOUT_SECONDS + 10)
    try:
        me = await bot.get_me()
        logger.info("Бот @%s запущен (polling)", me.get("username") or me.get("id"))

        offset: int | None = None
        while True:
            try:
                updates = await bot.get_updates(offset=offset, poll_timeout=POLL_TIMEOUT_SECONDS)
            except AdapterError as exc:
                logger.warning("getUpdates: %s — повтор через %ss", exc, BACKOFF_SECONDS)
                await asyncio.sleep(BACKOFF_SECONDS)
                continue

            allowed = await _allowed_users()
            for update in updates:
                update_id = update.get("update_id")
                try:
                    handled_command = await _handle_message(
                        bot, update, owner_id, dashboard_url, allowed
                    )
                    async with get_session_factory()() as session:
                        service = ApprovalBotService(session, bot)
                        result = await service.handle_update(
                            update,
                            owner_telegram_id=owner_id,
                            allowed_user_ids=set(allowed),
                        )
                        if not result.get("handled") and not handled_command:
                            # Текст после кнопки «На доработку» → комментарий ревьюера
                            text_result = await service.handle_text_update(
                                update, allowed_user_ids=set(allowed) | {owner_id},
                                bot_scope=str(me["id"]),
                            )
                            if text_result.get("handled"):
                                result = text_result
                        await session.commit()
                        await service.confirm_text_update(result)
                    if isinstance(update_id, int):
                        offset = update_id + 1
                    if result.get("handled"):
                        logger.info("update %s: %s", update_id, result)
                except Exception:  # одно обновление не роняет цикл
                    logger.exception("Ошибка обработки update %s; повторяем без ACK", update_id)
                    await asyncio.sleep(BACKOFF_SECONDS)
                    # Do not acknowledge subsequent updates over the failed one.
                    break
    finally:
        await bot.aclose()
        await dispose_engine()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:  # pragma: no cover
        logger.info("Остановлено пользователем")


if __name__ == "__main__":
    main()
