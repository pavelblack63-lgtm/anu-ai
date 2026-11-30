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
from app.services.approval_bot import ApprovalBotService

logger = logging.getLogger("manu.telegram_bot")

POLL_TIMEOUT_SECONDS = 25
BACKOFF_SECONDS = 5


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )


async def _handle_message(bot: HttpTelegramBot, update: dict, owner_id: int, dashboard_url: str) -> None:
    """Минимальный ответ на /start и /help — без бизнес-логики согласования."""
    message = update.get("message")
    if not isinstance(message, dict):
        return
    text = str(message.get("text") or "")
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return
    from_id = (message.get("from") or {}).get("id")

    if not text.startswith("/"):
        return

    if from_id != owner_id:
        # §6.11: посторонний не получает ни согласования, ни деталей
        await bot.send_message(chat_id, "Доступ только для владельца канала.")
        return

    if text.startswith(("/start", "/help")):
        await bot.send_message(
            chat_id,
            "MANU AI — бот согласования публикаций.\n\n"
            "Сюда приходят материалы на согласование с кнопками "
            "«Одобрить», «Отклонить», «На доработку».\n\n"
            f"Dashboard: {dashboard_url}",
        )


async def run() -> None:
    settings = get_settings()
    _configure_logging(settings.log_level)

    if not settings.telegram_bot_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN не настроен — бот согласования не может запуститься")
    if settings.telegram_owner_user_id is None:
        # §6.11: без ID владельца любое согласование небезопасно
        raise SystemExit(
            "TELEGRAM_OWNER_USER_ID не настроен — согласование запрещено (§6.11). "
            "Привяжите владельца: python -m app.scripts.create_owner"
        )

    owner_id = settings.telegram_owner_user_id
    dashboard_url = settings.telegram_dashboard_url

    # Таймаут клиента должен быть больше long-poll таймаута
    bot = HttpTelegramBot(settings.telegram_bot_token, timeout=POLL_TIMEOUT_SECONDS + 10)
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

            for update in updates:
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    offset = update_id + 1
                try:
                    await _handle_message(bot, update, owner_id, dashboard_url)
                    async with get_session_factory()() as session:
                        service = ApprovalBotService(session, bot)
                        result = await service.handle_update(update, owner_telegram_id=owner_id)
                        await session.commit()
                    if result.get("handled"):
                        logger.info("update %s: %s", update_id, result)
                except Exception:  # одно обновление не роняет цикл
                    logger.exception("Ошибка обработки update %s", update_id)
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
