"""Telegram Approval Bot: статус, уведомления, вебхук (Этап 8)."""

from __future__ import annotations

import secrets
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError
from app.adapters.telegram.base import TelegramBot
from app.api.deps import get_telegram_bot_adapter, require_owner
from app.api.http_errors import adapter_error_to_http
from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import Post, TelegramApprovalMessage, User
from app.schemas.telegram_bot import (
    TelegramMeOut,
    TelegramNotificationOut,
    TelegramStatusOut,
    TelegramWebhookOkOut,
    TelegramWebhookResultOut,
)
from app.services.app_settings import AppSettingsService
from app.services.approval_bot import (
    ApprovalBotError,
    ApprovalBotService,
    BotNotConfigured,
    approval_recipients,
)
from app.services.notification_outbox import deliver_review_event, get_or_enqueue_review_event
from app.services.posts import PostNotFound, PostService, PostStateError

router = APIRouter(prefix="/telegram", tags=["telegram-bot"])


def _bot_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (BotNotConfigured,)):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, PostNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, (PostStateError, ApprovalBotError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, AdapterError):
        return adapter_error_to_http(exc)
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/status", response_model=TelegramStatusOut, summary="Статус бота (OWNER)")
async def bot_status(
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
    bot: TelegramBot | None = Depends(get_telegram_bot_adapter),
) -> TelegramStatusOut:
    settings = get_settings()
    resolved = await AppSettingsService(session).telegram()
    return TelegramStatusOut(
        configured=bot is not None,
        bot_username=resolved.bot_username,
        owner_configured=resolved.owner_configured,
        webhook_secret_configured=bool(settings.telegram_webhook_secret),
        webhook_url_configured=bool(settings.telegram_webhook_url),
        bot_token_hint=resolved.bot_token_hint,
        owner_user_id=resolved.owner_user_id,
        dashboard_url=resolved.dashboard_url,
        source=resolved.source,
    )


@router.get("/me", response_model=TelegramMeOut, summary="Кто я (проверка токена)")
async def bot_me(
    _: User = Depends(require_owner),
    bot: TelegramBot | None = Depends(get_telegram_bot_adapter),
) -> TelegramMeOut:
    if bot is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram Bot токен не настроен",
        )
    try:
        data = await bot.get_me()
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc
    return TelegramMeOut(
        id=int(data.get("id", 0)),
        username=data.get("username"),
        first_name=data.get("first_name"),
    )


@router.post(
    "/notify/{post_id}",
    response_model=TelegramNotificationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Отправить публикацию на согласование в Telegram (OWNER)",
)
async def notify_post(
    post_id: uuid.UUID,
    _: User = Depends(require_owner),
    bot: TelegramBot | None = Depends(get_telegram_bot_adapter),
    session: AsyncSession = Depends(get_session),
) -> TelegramNotificationOut:
    if bot is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram Bot токен не настроен",
        )
    resolved = await AppSettingsService(session).telegram()
    if resolved.owner_user_id is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ID владельца не настроен: укажите его в Настройках → Telegram-бот",
        )

    post = await session.scalar(select(Post).where(Post.id == post_id).with_for_update())
    if post is None:
        raise HTTPException(status_code=404, detail="Публикация не найдена")
    version = await PostService(session).current_version(post_id)
    if post.status != "IN_REVIEW" or version is None:
        raise HTTPException(status_code=409, detail="Публикация не ожидает согласования")

    row_ids = []
    for chat_id, can_approve in await approval_recipients(session, resolved.owner_user_id):
        row = await get_or_enqueue_review_event(
            session, post=post, version=version, chat_id=chat_id, can_approve=can_approve
        )
        row_ids.append(row.id)
    if not row_ids:
        raise HTTPException(status_code=503, detail="Нет получателей согласования")
    await session.commit()

    owner_message: TelegramApprovalMessage | None = None
    owner_outcome = ""
    for index, row_id in enumerate(row_ids):
        outcome, message = await deliver_review_event(row_id, bot, resolved.dashboard_url or "")
        if index == 0:
            owner_message, owner_outcome = message, outcome
    if owner_message is None:
        if owner_outcome == "sending":
            raise HTTPException(status_code=409, detail="Уведомление уже отправляется")
        if owner_outcome in {"needs_review", "already_sent"}:
            raise HTTPException(status_code=409, detail="Требуется сверка доставки")
        raise HTTPException(status_code=503, detail="Доставка уведомления не подтверждена")
    return TelegramNotificationOut.model_validate(owner_message)


@router.post(
    "/webhook",
    response_model=TelegramWebhookResultOut,
    summary="Вебхук Telegram (секретный заголовок)",
)
async def telegram_webhook(
    update: dict,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
    bot: TelegramBot | None = Depends(get_telegram_bot_adapter),
    session: AsyncSession = Depends(get_session),
) -> TelegramWebhookResultOut:
    settings = get_settings()
    if not settings.telegram_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TELEGRAM_WEBHOOK_SECRET не настроен",
        )
    if not x_telegram_bot_api_secret_token or not secrets.compare_digest(
        x_telegram_bot_api_secret_token, settings.telegram_webhook_secret
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Неверный секрет вебхука")
    if bot is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram Bot токен не настроен",
        )

    service = ApprovalBotService(session, bot)
    resolved = await AppSettingsService(session).telegram()
    owner_id = resolved.owner_user_id or settings.telegram_owner_user_id
    recipients = await approval_recipients(session, owner_id)
    allowed_ids = {chat_id for chat_id, _ in recipients}
    # A Telegram token begins with the bot ID. Never persist its secret part.
    bot_scope = resolved.bot_token.split(":", 1)[0] if resolved.bot_token else "default"
    try:
        result = await service.handle_update(
            update, owner_telegram_id=owner_id, allowed_user_ids=allowed_ids,
        )
        if not result.get("handled") and isinstance(update.get("message"), dict):
            result = await service.handle_text_update(
                update, allowed_user_ids=allowed_ids | ({owner_id} if owner_id else set()),
                bot_scope=bot_scope,
            )
    except Exception as exc:
        raise _bot_error(exc) from exc

    await session.commit()
    await service.confirm_text_update(result)
    return TelegramWebhookResultOut(
        handled=bool(result.get("handled")),
        reason=result.get("reason"),
        action=result.get("action"),
        post_id=result.get("post_id"),
        edit_error=result.get("edit_error"),
        rework_status=result.get("rework_status"),
    )


@router.post(
    "/set-webhook",
    response_model=TelegramWebhookOkOut,
    summary="Установить вебхук (OWNER)",
)
async def set_webhook(
    _: User = Depends(require_owner),
    bot: TelegramBot | None = Depends(get_telegram_bot_adapter),
) -> TelegramWebhookOkOut:
    settings = get_settings()
    if bot is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram Bot токен не настроен",
        )
    if not settings.telegram_webhook_url:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="TELEGRAM_WEBHOOK_URL не настроен",
        )
    try:
        await bot.set_webhook(
            settings.telegram_webhook_url,
            secret_token=settings.telegram_webhook_secret or None,
        )
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc
    return TelegramWebhookOkOut()
