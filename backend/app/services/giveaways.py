"""Правила розыгрыша, заявки и однократное определение победителя."""

import re
import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterResponseError, AdapterUnavailable
from app.adapters.telegram.http_bot import HttpTelegramBot
from app.core.config import get_settings
from app.domain.models import Channel, Giveaway, GiveawayEntry, Post, PostVersion
from app.schemas.giveaways import LaunchRequest
from app.services.app_settings import AppSettingsService
from app.services.auth import write_audit
from app.services.giveaway_ideas import MSK
from app.services.posts import PUBLISHED, PostService, PublishBlocked
from app.services.primary_channel import is_primary_channel


async def participant_bot(session: AsyncSession) -> HttpTelegramBot:
    settings = AppSettingsService(session)
    token = get_settings().giveaway_bot_token.strip()
    if not token:
        raise AdapterUnavailable("Задайте GIVEAWAY_BOT_TOKEN для бота розыгрышей")
    if token in {(await settings.telegram()).bot_token, (await settings.publishing()).token}:
        raise AdapterUnavailable("Для заявок нужен отдельный бот без прав публикации")
    return HttpTelegramBot(token, timeout=35)


async def _check_bot(
    session: AsyncSession, bot: HttpTelegramBot, g: Giveaway, *, configure: bool = False
) -> None:
    target = (await AppSettingsService(session).publishing()).channel
    if not target:
        raise AdapterUnavailable("Настройте канал публикации в MANU")
    me = await bot.get_me()
    chat = await bot.get_chat(target)
    username = chat.get("username", "")
    bot_name = me.get("username", "")
    chat_id = chat.get("id")
    if (
        chat.get("type") != "channel"
        or not isinstance(chat_id, int)
        or chat_id >= 0
        or not isinstance(me.get("id"), int)
        or not all(re.fullmatch(r"[a-zA-Z0-9_]{4,32}", n or "") for n in (username, bot_name))
    ):
        raise AdapterResponseError("Нужны публичный Telegram-канал и бот с именем")
    channel = await session.get(Channel, g.channel_id)
    # Архив Telegram Desktop хранит положительный ID канала, Bot API — -100…
    if chat_id not in {channel.telegram_id, -1000000000000 - channel.telegram_id}:
        raise ValueError("Выбранный канал отличается от канала публикации")
    if (await bot.get_chat_member(chat_id, me["id"])).get("status") != "administrator":
        raise ValueError("Добавьте бота розыгрышей в администраторы канала")
    if configure:
        g.chat_id, g.channel_username, g.bot_username = chat_id, username, bot_name
    elif (g.chat_id, g.channel_username, g.bot_username) != (chat_id, username, bot_name):
        raise ValueError("Изменился канал или бот розыгрыша. Проверьте настройки.")


def _snapshot(g: Giveaway, *, result: bool) -> dict:
    if result:
        if g.winner_ticket:
            rules = (
                f"Приз — {g.prize}.\nПобедил билет № {g.winner_ticket}! "
                "Нажмите «Проверить результат» и отправьте личный код из бота "
                f"организатору {g.contact}."
            )
        else:
            rules = "К моменту розыгрыша не осталось подходящих заявок. Приз не разыгран."
    else:
        deadline = g.closes_at.astimezone(MSK).strftime("%d.%m.%Y в %H:%M")
        rules = (
            f"Приз — {g.prize}.\n\n"
            f"Подпишитесь на @{g.channel_username} и нажмите «Участвовать». "
            "В боте нажмите «Старт» и получите номер билета. Одна заявка на аккаунт.\n\n"
            f"Приём заявок закроется {deadline} мск. После этого случайно выберем "
            "одного победителя среди тех, кто остался подписан. "
            "Номер билета объявим здесь. Личный код для получения приза будет в боте."
        )
    return {
        "id": str(g.id),
        "chat_id": g.chat_id,
        "channel": "@" + g.channel_username,
        "contact": g.contact,
        "rules": rules,
        "text": "Проверить результат" if result else "Участвовать",
        "url": f"https://t.me/{g.bot_username}?start=g_{g.id.hex}",
    }


async def validate_giveaway(session: AsyncSession, post: Post, version: PostVersion) -> None:
    """Условия и URL фиксируются в версии. Обычные публикации не меняются."""
    if version.giveaway is None:
        return
    g = await session.scalar(
        select(Giveaway).where(
            (Giveaway.announcement_id == post.id) | (Giveaway.result_id == post.id)
        )
    )
    if g is None or g.channel_id != post.channel_id:
        raise PublishBlocked("Розыгрыш не соответствует публикации")
    if not await is_primary_channel(session, g.channel_id):
        raise PublishBlocked("Розыгрыши доступны только для основного канала")
    result = g.result_id == post.id
    meta = _snapshot(g, result=result)
    if version.giveaway != meta or meta["rules"] not in version.content:
        raise PublishBlocked("Изменились условия или кнопка розыгрыша")
    if len(version.media_ids or []) > 1:
        raise PublishBlocked("Для кнопки розыгрыша оставьте не более одного фото")
    if not result and (
        datetime.now(UTC) >= g.closes_at or (post.scheduled_at and post.scheduled_at >= g.closes_at)
    ):
        raise PublishBlocked("Анонс должен выйти до завершения приёма заявок")


async def _lock(session: AsyncSession, giveaway_id: uuid.UUID) -> Giveaway:
    row = await session.get(Giveaway, giveaway_id, with_for_update=True, populate_existing=True)
    if row is None or not await is_primary_channel(session, row.channel_id):
        raise ValueError("Розыгрыш не найден")
    return row


async def _review_post(
    session: AsyncSession,
    g: Giveaway,
    owner_id: uuid.UUID,
    title: str,
    intro: str,
    *,
    result: bool,
) -> uuid.UUID:
    restored = result and g.result_id is not None
    meta = _snapshot(g, result=result)
    posts = PostService(session)
    post, _ = await posts.create(
        channel_id=g.channel_id,
        title=title,
        content=f"{intro}\n\n{meta['rules']}",
        giveaway=meta,
        created_by_id=owner_id,
    )
    if result:
        g.result_id = post.id
    else:
        g.announcement_id = post.id
    if not get_settings().telegram_review_require_photo:
        await posts.submit(post.id)
    await write_audit(
        session,
        action=(
            "giveaway_result_restored"
            if restored
            else "giveaway_drawn"
            if result
            else "giveaway_submitted"
        ),
        user_id=owner_id,
        entity="giveaway",
        entity_id=str(g.id),
        detail={"post_id": str(post.id), "winner_ticket": g.winner_ticket},
    )
    return post.id


async def launch(
    session: AsyncSession,
    bot: HttpTelegramBot,
    giveaway_id: uuid.UUID,
    owner_id: uuid.UUID,
    data: LaunchRequest,
) -> uuid.UUID:
    g = await _lock(session, giveaway_id)
    if g.announcement_id and (await session.get(Post, g.announcement_id)).status != "CANCELLED":
        raise ValueError("Анонс для этой недели уже создан")
    closes_at = data.closes_at.astimezone(UTC).replace(second=0, microsecond=0)
    if closes_at <= datetime.now(UTC):
        raise ValueError("Выберите будущую дату окончания")
    await _check_bot(session, bot, g, configure=True)
    g.prize, g.closes_at, g.contact = data.prize, closes_at, data.contact
    return await _review_post(
        session,
        g,
        owner_id,
        f"Розыгрыш · {data.title}",
        data.intro,
        result=False,
    )


async def _subscribed(bot: HttpTelegramBot, chat_id: int, user_id: int) -> bool:
    info = await bot.get_chat_member(chat_id, user_id)
    status = info.get("status")
    if status in {"member", "administrator", "creator"}:
        return True
    if status in {"left", "kicked"}:
        return False
    if status == "restricted" and isinstance(info.get("is_member"), bool):
        return info["is_member"]
    raise AdapterResponseError("Telegram не подтвердил статус подписки")


async def enter(
    session: AsyncSession,
    bot: HttpTelegramBot,
    giveaway_id: uuid.UUID,
    user_id: int,
) -> tuple[str, str | None]:
    """Вызывается только из личного диалога. Повтор возвращает прежний билет."""
    g = await session.get(Giveaway, giveaway_id)
    if (
        not g
        or not await is_primary_channel(session, g.channel_id)
        or not g.announcement_id
        or (await session.get(Post, g.announcement_id)).status != PUBLISHED
    ):
        return "Приём заявок ещё не открыт.", None
    existing = await session.scalar(
        select(GiveawayEntry.ticket).where(
            GiveawayEntry.giveaway_id == g.id, GiveawayEntry.telegram_id == user_id
        )
    )
    if g.result_id and (await session.get(Post, g.result_id)).status == PUBLISHED:
        if existing and existing == g.winner_ticket:
            return (
                f"Вы выиграли! Билет № {existing}. Отправьте личный код "
                f"<code>{g.claim_code}</code> организатору {g.contact}. "
                "Не публикуйте код в канале.",
                None,
            )
        if not g.winner_ticket:
            return "Розыгрыш завершён без победителя.", None
        return "Розыгрыш завершён. Спасибо за интерес! Вы не выиграли.", None
    if datetime.now(UTC) >= g.closes_at:
        return "Приём заявок завершён. Дождитесь итогов в канале.", None
    if not await _subscribed(bot, g.chat_id, user_id):
        return "Подпишитесь на канал и нажмите «Проверить подписку».", g.channel_username

    # Блокируем завершение лишь на запись, без сетевого вызова под блокировкой.
    await session.refresh(g, with_for_update={"read": True})
    if g.drawn_at or datetime.now(UTC) >= g.closes_at:
        return "Приём заявок завершён.", None
    ticket = existing
    if not ticket:
        ticket = await session.scalar(
            insert(GiveawayEntry)
            .values(giveaway_id=g.id, telegram_id=user_id, ticket=secrets.token_hex(6).upper())
            .on_conflict_do_nothing(index_elements=["giveaway_id", "telegram_id"])
            .returning(GiveawayEntry.ticket)
        )
        if not ticket:
            ticket = await session.scalar(
                select(GiveawayEntry.ticket).where(
                    GiveawayEntry.giveaway_id == g.id, GiveawayEntry.telegram_id == user_id
                )
            )
    return (
        f"Вы участвуете! Ваш билет № <code>{ticket}</code>. Оставайтесь подписаны до итогов.",
        None,
    )


async def draw(
    session: AsyncSession,
    bot: HttpTelegramBot,
    giveaway_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> uuid.UUID:
    g = await _lock(session, giveaway_id)
    if g.result_id:
        if (await session.get(Post, g.result_id)).status != "CANCELLED":
            return g.result_id
        # Восстановление отменённой карточки без повторного выбора победителя.
        return await _review_post(
            session, g, owner_id, f"Итоги · {g.prize}", "Итоги розыгрыша MANU", result=True
        )
    if (
        not g.announcement_id
        or (await session.get(Post, g.announcement_id)).status != PUBLISHED
        or datetime.now(UTC) < g.closes_at
    ):
        raise ValueError("Розыгрыш не опубликован или приём заявок ещё идёт")
    await _check_bot(session, bot, g)
    entries = list(
        await session.scalars(select(GiveawayEntry).where(GiveawayEntry.giveaway_id == g.id))
    )
    # Равномерная перестановка и первый подписчик дают равные шансы всем
    # оставшимся подписчикам. При сбое Telegram не пропускаем кандидата.
    secrets.SystemRandom().shuffle(entries)
    for entry in entries:
        if await _subscribed(bot, g.chat_id, entry.telegram_id):
            g.winner_ticket = entry.ticket
            g.claim_code = secrets.token_hex(12).upper()
            break
    g.drawn_at = datetime.now(UTC)
    return await _review_post(
        session,
        g,
        owner_id,
        f"Итоги · {g.prize}",
        "Итоги розыгрыша MANU",
        result=True,
    )
