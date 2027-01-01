"""Панель владельца. Подписчики участвуют только через Telegram."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.adapters.errors import AdapterError
from app.adapters.telegram.http_bot import HttpTelegramBot
from app.agents.orchestrator import AITaskRunner
from app.api.deps import get_orchestrator, require_owner
from app.api.http_errors import adapter_error_to_http
from app.api.rate_limit import rate_limit_ai
from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import Giveaway, GiveawayEntry, Post, User
from app.schemas.giveaways import GenerateRequest, LaunchRequest
from app.services.giveaway_ideas import generate_week, week_start
from app.services.giveaways import draw, launch, participant_bot
from app.services.primary_channel import is_primary_channel

router = APIRouter(prefix="/giveaways", tags=["giveaways"], dependencies=[Depends(require_owner)])


async def get_participant_bot(
    session: AsyncSession = Depends(get_session),
) -> AsyncIterator[HttpTelegramBot]:
    try:
        bot = await participant_bot(session)
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc
    try:
        yield bot
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    finally:
        await bot.aclose()


@router.get("")
async def overview(channel_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> dict:
    if not await is_primary_channel(session, channel_id):
        raise HTTPException(404, "Розыгрыши доступны только для основного канала")
    announcement = aliased(Post)
    result = aliased(Post)
    count = (
        select(func.count(GiveawayEntry.id))
        .where(GiveawayEntry.giveaway_id == Giveaway.id)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(Giveaway, announcement.status, result.status, count)
        .outerjoin(announcement, announcement.id == Giveaway.announcement_id)
        .outerjoin(result, result.id == Giveaway.result_id)
        .where(Giveaway.channel_id == channel_id)
        .order_by(Giveaway.week_of.desc())
        .limit(52)
    )
    now = datetime.now(UTC)
    return {
        "week_of": week_start(),
        "review_photo_required": get_settings().telegram_review_require_photo,
        "interval_weeks": get_settings().giveaway_interval_weeks,
        "weekly": channel_id == get_settings().giveaway_weekly_channel_id,
        "bot_configured": bool(get_settings().giveaway_bot_token),
        "items": [
            {
                "id": g.id,
                "week_of": g.week_of,
                "variants": g.variants,
                "source": g.source,
                "announcement_id": g.announcement_id,
                "announcement_status": status,
                "prize": g.prize,
                "closes_at": g.closes_at,
                "entries": total,
                "can_draw": status == "PUBLISHED" and not g.result_id and g.closes_at <= now,
                "drawn_at": g.drawn_at,
                "winner_ticket": g.winner_ticket,
                "claim_code": g.claim_code,
                "result_id": g.result_id,
                "result_status": result_status,
            }
            for g, status, result_status, total in rows
        ],
    }


@router.post("/generate", dependencies=[Depends(rate_limit_ai)])
async def generate(
    request: GenerateRequest,
    owner: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
    runner: AITaskRunner = Depends(get_orchestrator),
) -> dict:
    try:
        g = await generate_week(
            session,
            request.channel_id,
            runner if request.source == "ai" else None,
            actor_id=owner.id,
        )
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    await session.commit()
    return {"id": g.id}


@router.post("/{giveaway_id}/launch")
async def submit_announcement(
    giveaway_id: uuid.UUID,
    request: LaunchRequest,
    owner: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
    bot: HttpTelegramBot = Depends(get_participant_bot),
) -> dict:
    post_id = await launch(session, bot, giveaway_id, owner.id, request)
    await session.commit()
    return {"post_id": post_id}


@router.post("/{giveaway_id}/draw")
async def draw_winner(
    giveaway_id: uuid.UUID,
    owner: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
    bot: HttpTelegramBot = Depends(get_participant_bot),
) -> dict:
    post_id = await draw(session, bot, giveaway_id, owner.id)
    await session.commit()
    return {"post_id": post_id}
