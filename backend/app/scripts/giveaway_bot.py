"""Отдельный бот участия. Только личные сообщения из Telegram getUpdates."""

import asyncio
import logging
import re
import uuid
from contextlib import suppress

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError
from app.adapters.telegram.http_bot import HttpTelegramBot
from app.db.session import dispose_engine, get_session_factory
from app.services.giveaways import enter, participant_bot

logger = logging.getLogger("manu.giveaway_bot")


async def handle_update(session: AsyncSession, bot: HttpTelegramBot, update: dict) -> None:
    callback = update.get("callback_query") or {}
    message = (callback or update).get("message") or {}
    chat = message.get("chat") or {}
    sender = (callback or message).get("from") or {}
    uid = sender.get("id")
    if (
        chat.get("type") != "private"
        or not isinstance(uid, int)
        or uid <= 0
        or chat.get("id") != uid
        or sender.get("is_bot") is not False
    ):
        return
    if callback:
        with suppress(AdapterError):
            await bot.answer_callback_query(callback["id"])
        payload = callback.get("data") or ""
    else:
        text = message.get("text") or ""
        if not text.startswith("/start"):
            return
        payload = text.removeprefix("/start ").strip()
    if not re.fullmatch(r"g_[0-9a-f]{32}", payload):
        await bot.send_message(uid, "Откройте розыгрыш в канале и нажмите кнопку под постом.")
        return
    try:
        reply, channel = await enter(session, bot, uuid.UUID(hex=payload[2:]), uid)
        await session.commit()
    except AdapterError:
        await session.rollback()
        logger.warning("Telegram не подтвердил подписку")
        reply, channel = "Не удалось проверить подписку. Повторите попытку.", ""
    keyboard = None
    if channel is not None:
        rows = []
        if channel:
            rows.append([{"text": "Подписаться", "url": f"https://t.me/{channel}"}])
        rows.append([{"text": "Проверить подписку", "callback_data": payload}])
        keyboard = {"inline_keyboard": rows}
    await bot.send_message(uid, reply, reply_markup=keyboard)


async def run() -> None:
    factory = get_session_factory()
    async with factory() as session:
        bot = await participant_bot(session)
    offset = None
    try:
        while True:
            try:
                updates = await bot.get_updates(offset=offset, poll_timeout=25)
            except AdapterError:
                logger.warning("Ошибка getUpdates, повтор через 5 секунд")
                await asyncio.sleep(5)
                continue
            for update in updates:
                try:
                    async with factory() as session:
                        await handle_update(session, bot, update)
                except Exception as exc:
                    # Не пишем update, параметры SQL или Telegram ID в лог.
                    logger.error("Ошибка обработки заявки (%s)", type(exc).__name__)
                offset = update["update_id"] + 1
    finally:
        await bot.aclose()
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(run())
