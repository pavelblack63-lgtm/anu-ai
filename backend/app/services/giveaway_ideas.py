"""Одна подборка на канал и календарную неделю по московскому времени."""

import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterResponseError
from app.agents.orchestrator import AITaskRunner
from app.domain.models import Giveaway
from app.schemas.giveaways import Proposals
from app.services.auth import write_audit
from app.services.primary_channel import primary_channel

MSK = ZoneInfo("Europe/Moscow")

# Авторские варианты для ручного старта. Никогда не выдаём их за ответ модели.
TEMPLATES = [
    {
        "audience": "Клиенты",
        "title": "С чем это носить?",
        "intro": (
            "У вас тоже есть вещь, которая нравится, но каждый раз остаётся на вешалке? "
            "Победитель пришлёт мне её фото. Я покажу, с чем её сочетать для работы и выходных."
        ),
        "prize": "Разбор одной вещи по фото и два образа с ней",
    },
    {
        "audience": "Клиенты",
        "title": "Мой лукбук на неделю",
        "intro": (
            "В понедельник — встреча, в пятницу — ужин с друзьями. Что надеть? "
            "Расскажите мне о своих планах после победы, и я соберу образы под ваш ритм жизни."
        ),
        "prize": "Персональный лукбук из пяти образов на неделю",
    },
    {
        "audience": "Бренды",
        "title": "Три модели для вашего бренда",
        "intro": (
            "Какие вещи добавить в следующую коллекцию, чтобы они сочетались с тем, "
            "что уже есть в ассортименте? Посмотрю линейку бренда победителя "
            "и предложу три позиции с пояснением роли каждой."
        ),
        "prize": "Подборка трёх моделей для следующего сезона без разработки лекал",
    },
]


def week_start() -> date:
    today = datetime.now(MSK).date()
    return today - timedelta(days=today.weekday())


def is_cycle_week(week: date, start: date, interval: int) -> bool:
    days = (week - start).days
    return days >= 0 and days % (interval * 7) == 0


async def generate_week(
    session: AsyncSession,
    channel_id: uuid.UUID,
    runner: AITaskRunner | None,
    *,
    actor_id: uuid.UUID | None = None,
) -> Giveaway:
    """Резервируем неделю до вызова AI. При любой ошибке транзакция откатится."""
    channel = await primary_channel(session)
    if channel is None or channel.id != channel_id:
        raise ValueError("Розыгрыши доступны только для основного канала")
    week = week_start()
    new_id = await session.scalar(
        insert(Giveaway)
        .values(channel_id=channel_id, week_of=week, variants=[], source="pending")
        .on_conflict_do_nothing(index_elements=["channel_id", "week_of"])
        .returning(Giveaway.id)
    )
    if new_id is None:
        return (
            await session.scalars(
                select(Giveaway).where(Giveaway.channel_id == channel_id, Giveaway.week_of == week)
            )
        ).one()
    batch = await session.get(Giveaway, new_id)
    if runner is None:
        proposals = Proposals(variants=TEMPLATES)
        batch.source = "templates"
    else:
        previous = await session.scalars(
            select(Giveaway.variants)
            .where(Giveaway.channel_id == channel_id, Giveaway.week_of < week)
            .order_by(Giveaway.week_of.desc())
            .limit(4)
        )
        result = await runner.run(
            "text_generation",
            {
                "format": "giveaway_proposals",
                "task": (
                    "Предложи три разных еженедельных розыгрыша от лица Екатерины MANU. "
                    "Первый — быстрый разбор для клиента, второй — персональная услуга стилиста, "
                    "третий — продуктовая идея для бренда или селлера. "
                    "Каждый intro — самостоятельное живое начало поста с пользой приза. "
                    "Не обещай приз каждому. Без ссылок, контактов, цен, статистики, дат, "
                    "подписи, CTA и правил — платформа добавит их сама. Не повторяй прошлые темы. "
                    "Верни только JSON по схеме в response_schema."
                ),
                "response_schema": Proposals.model_json_schema(),
            },
            {
                "channel": channel.title,
                "week": week.isoformat(),
                "previous_titles": [v["title"] for group in previous for v in group],
            },
            json_output=True,
            timeout_seconds=120,
        )
        try:
            proposals = Proposals.model_validate(result.data)
        except ValidationError as exc:
            raise AdapterResponseError(
                "AI не вернул три разных предложения для обеих аудиторий. Повторите генерацию."
            ) from exc
        batch.source = result.source
    batch.variants = proposals.model_dump()["variants"]
    await write_audit(
        session,
        action="giveaway_generated",
        user_id=actor_id,
        entity="giveaway",
        entity_id=str(batch.id),
        detail={"source": batch.source},
    )
    return batch
