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
from app.domain.models import TelegramApprovalMessage, User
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
)
from app.services.auth import get_user_roles
from app.services.posts import PostNotFound, PostStateError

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


@router.get("/status", response_model=TelegramStatusOut, summary="Статус бота")
async def bot_status(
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

    service = ApprovalBotService(session, bot)
    notifications: list[TelegramApprovalMessage] = []
    failures: list[Exception] = []
    for chat_id, can_approve in await _approval_recipients(session, resolved.owner_user_id):
        try:
            notifications.append(
                await service.notify_post(
                    post_id,
                    chat_id=chat_id,
                    dashboard_url=resolved.dashboard_url or "",
                    allow_approve=can_approve,
                )
            )
        except Exception as exc:  # недоступный чат не должен блокировать остальных
            failures.append(exc)
    if not notifications and failures:
        raise _bot_error(failures[0]) from failures[0]

    if not notifications:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Нет получателей согласования: привяжите Telegram к OWNER/EDITOR",
        )
    await session.commit()
    # Ответ — карточка OWNER (первый получатель в списке).
    await session.refresh(notifications[0])
    return TelegramNotificationOut.model_validate(notifications[0])


async def _approval_recipients(
    session: AsyncSession, owner_telegram_id: int | None
) -> list[tuple[int, bool]]:
    """OWNER первым (с правом одобрения), затем редакторы (без него)."""
    rows = await session.scalars(
        select(User).where(User.is_active.is_(True), User.telegram_user_id.is_not(None))
    )
    owners: list[int] = []
    editors: list[int] = []
    for user in rows:
        roles = await get_user_roles(session, user.id)
        if "OWNER" in roles:
            owners.append(int(user.telegram_user_id))
        elif "EDITOR" in roles:
            editors.append(int(user.telegram_user_id))
    if not owners and owner_telegram_id is not None:
        owners.append(int(owner_telegram_id))
    return [(chat_id, True) for chat_id in owners] + [(chat_id, False) for chat_id in editors]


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
    try:
        result = await service.handle_update(
            update, owner_telegram_id=settings.telegram_owner_user_id
        )
    except Exception as exc:
        raise _bot_error(exc) from exc

    await session.commit()
    return TelegramWebhookResultOut(
        handled=bool(result.get("handled")),
        reason=result.get("reason"),
        action=result.get("action"),
        post_id=result.get("post_id"),
        edit_error=result.get("edit_error"),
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
