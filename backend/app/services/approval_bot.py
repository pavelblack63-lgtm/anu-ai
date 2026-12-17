"""Telegram Approval Bot (Этап 8).

Поток:
  submit → уведомление OWNER'у с кнопками → callback → PostService.approve/reject.

Безопасность:
  * callback принимается только от `TELEGRAM_OWNER_USER_ID`;
  * пользователь должен существовать, быть активным и иметь роль OWNER;
  * кнопки содержат одноразовый случайный токен, а не доверенные данные;
  * версия публикации сверяется — устаревшее уведомление не одобряет новую;
  * бот не публикует: только согласует/отклоняет.
"""

from __future__ import annotations

import html
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError
from app.adapters.telegram.base import TelegramBot
from app.domain.models import Post, PostVersion, TelegramApprovalMessage, User
from app.services.auth import get_user_roles, write_audit
from app.services.posts import PostError, PostNotFound, PostService

MAX_TEXT = 3800
MAX_CONTENT = 900


class ApprovalBotError(Exception):
    """Базовая ошибка approval-бота."""


class BotNotConfigured(ApprovalBotError):
    """Нет токена/владельца — работать нельзя (fail-closed)."""


class BotSecurityError(ApprovalBotError):
    """Callback пришёл не от владельца или без прав."""


def _escape(value: str) -> str:
    return html.escape(value, quote=False)


class ApprovalBotService:
    """Уведомления и обработка callback-кнопок."""

    def __init__(
        self,
        session: AsyncSession,
        bot: TelegramBot | None,
    ) -> None:
        self.session = session
        self.bot = bot

    # --- Уведомление ----------------------------------------------------

    async def notify_post(
        self,
        post_id: uuid.UUID,
        *,
        chat_id: int,
        dashboard_url: str,
        allow_approve: bool = True,
    ) -> TelegramApprovalMessage:
        if self.bot is None:
            raise BotNotConfigured("Telegram Bot токен не настроен")

        posts = PostService(self.session)
        post = await posts.get(post_id)
        version = await posts.current_version(post_id)
        if version is None:
            raise PostNotFound("У публикации нет версии")
        if post.status != "IN_REVIEW":
            raise PostError(f"Уведомление отправляется для IN_REVIEW, а не {post.status}")

        token = secrets.token_urlsafe(32)
        text = self._notification_text(post, version, dashboard_url)
        keyboard = self._keyboard(token, dashboard_url, allow_approve=allow_approve)

        message = await self.bot.send_message(chat_id, text, reply_markup=keyboard)
        row = TelegramApprovalMessage(
            post_id=post.id,
            post_version_id=version.id,
            chat_id=chat_id,
            message_id=message.get("message_id"),
            callback_token=token,
            status="pending",
        )
        self.session.add(row)
        await self.session.flush()
        return row

    # --- Callback -------------------------------------------------------

    async def handle_update(
        self,
        update: dict[str, Any],
        *,
        owner_telegram_id: int | None,
        allowed_user_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        if self.bot is None:
            raise BotNotConfigured("Telegram Bot токен не настроен")
        if owner_telegram_id is None:
            raise BotNotConfigured("TELEGRAM_OWNER_USER_ID не настроен — согласование запрещено")

        callback = update.get("callback_query")
        if not isinstance(callback, dict):
            return {"handled": False, "reason": "no_callback"}

        callback_id = str(callback.get("id") or "")
        from_data = callback.get("from")
        from_id = int(from_data.get("id")) if isinstance(from_data, dict) else 0

        allowed = set(allowed_user_ids or set())
        allowed.add(int(owner_telegram_id))
        if from_id not in allowed:
            await self._answer(callback_id, "Нет доступа")
            return {"handled": False, "reason": "not_owner"}

        action, _, token = str(callback.get("data") or "").partition(":")
        if not token:
            await self._answer(callback_id, "Кнопка устарела")
            return {"handled": False, "reason": "no_token"}

        notification = await self.session.scalar(
            select(TelegramApprovalMessage).where(TelegramApprovalMessage.callback_token == token)
        )
        if notification is None:
            await self._answer(callback_id, "Уведомление не найдено")
            return {"handled": False, "reason": "unknown_token"}

        if notification.status != "pending":
            await self._answer(callback_id, "Уже обработано")
            await self._edit_result(notification, "ℹ️ Уже обработано")
            return {"handled": False, "reason": "already_processed"}

        user = await self.session.scalar(select(User).where(User.telegram_user_id == from_id))
        if user is None or not user.is_active:
            await self._answer(callback_id, "Пользователь не найден")
            return {"handled": False, "reason": "unknown_user"}

        roles = await get_user_roles(self.session, user.id)
        # Одобрять может только OWNER (§ iron rule 1); редактор — отклонять/дорабатывать.
        if action == "approve" and "OWNER" not in roles:
            await self._answer(callback_id, "Одобрить может только владелец")
            return {"handled": False, "reason": "not_owner_role"}
        if action in {"reject", "revise"} and not ({"OWNER", "EDITOR"} & set(roles)):
            await self._answer(callback_id, "Требуется роль OWNER или EDITOR")
            return {"handled": False, "reason": "no_action_role"}

        posts = PostService(self.session)
        version = await posts.current_version(notification.post_id)
        if version is None or version.id != notification.post_version_id:
            notification.status = "expired"
            await self.session.flush()
            await self._answer(callback_id, "Версия изменилась")
            await self._edit_result(notification, "⚠️ Версия изменилась — согласование не применено")
            return {"handled": False, "reason": "stale_version"}

        if action == "approve":
            try:
                await posts.approve(notification.post_id, user)
                # Переводим в SCHEDULED, если есть время публикации
                if notification.post_id:
                    try:
                        await posts.mark_scheduled(notification.post_id)
                    except PostError:
                        pass  # нет scheduled_at или уже SCHEDULED — игнорируем
            except PostError as exc:
                notification.status = "expired"
                await self.session.flush()
                await self._answer(callback_id, "Не удалось одобрить")
                await self._edit_result(notification, f"⚠️ {_escape(str(exc))}")
                return {"handled": False, "reason": "state_error"}
            notification.status = "approved"
            await write_audit(
                self.session,
                action="telegram_approve",
                user_id=user.id,
                entity="post",
                entity_id=str(notification.post_id),
                detail={"notification_id": str(notification.id)},
            )
            result_text = "✅ Публикация одобрена"
        elif action in {"reject", "revise"}:
            reason = (
                "Отклонено через Telegram"
                if action == "reject"
                else "Возвращено на доработку через Telegram"
            )
            try:
                await posts.reject(notification.post_id, user, reason)
            except PostError as exc:
                notification.status = "expired"
                await self.session.flush()
                await self._answer(callback_id, "Не удалось отклонить")
                await self._edit_result(notification, f"⚠️ {_escape(str(exc))}")
                return {"handled": False, "reason": "state_error"}
            notification.status = "rejected" if action == "reject" else "revised"
            await write_audit(
                self.session,
                action="telegram_reject" if action == "reject" else "telegram_revise",
                user_id=user.id,
                entity="post",
                entity_id=str(notification.post_id),
                detail={"notification_id": str(notification.id), "reason": reason},
            )
            result_text = (
                "❌ Публикация отклонена" if action == "reject" else "↩️ Возвращено на доработку"
            )
        else:
            await self._answer(callback_id, "Неизвестное действие")
            return {"handled": False, "reason": "unknown_action"}

        notification.responded_by_user_id = user.id
        notification.responded_at = datetime.now(UTC)
        await self.session.flush()

        await self._answer(callback_id, result_text)
        edit_error = await self._edit_result(notification, result_text)
        result: dict[str, Any] = {
            "handled": True,
            "action": action,
            "post_id": str(notification.post_id),
        }
        if edit_error:
            result["edit_error"] = edit_error
        return result

    # --- Вспомогательное ------------------------------------------------

    def _keyboard(
        self, token: str, dashboard_url: str, *, allow_approve: bool = True
    ) -> dict[str, Any]:
        first_row: list[dict[str, Any]] = []
        if allow_approve:
            first_row.append({"text": "✅ Одобрить", "callback_data": f"approve:{token}"})
        first_row.append({"text": "❌ Отклонить", "callback_data": f"reject:{token}"})
        return {
            "inline_keyboard": [
                first_row,
                [
                    {"text": "↩️ На доработку", "callback_data": f"revise:{token}"},
                    {"text": "Открыть Dashboard", "url": dashboard_url},
                ],
            ]
        }

    async def _answer(self, callback_id: str, text: str) -> None:
        if not callback_id or self.bot is None:
            return
        try:
            await self.bot.answer_callback_query(callback_id, text=text)
        except AdapterError:
            # Ответ на callback не влияет на согласование
            return

    async def _edit_result(
        self, notification: TelegramApprovalMessage, result_text: str
    ) -> str | None:
        if self.bot is None or notification.message_id is None:
            return None
        title = result_text
        try:
            await self.bot.edit_message_text(
                notification.chat_id,
                notification.message_id,
                title,
                reply_markup={"inline_keyboard": []},
            )
        except AdapterError as exc:
            return str(exc)
        return None

    def _notification_text(self, post: Post, version: PostVersion, dashboard_url: str) -> str:
        content = _escape((version.content or "").strip())
        if len(content) > MAX_CONTENT:
            content = content[:MAX_CONTENT] + "…"
        scheduled = (
            post.scheduled_at.strftime("%d.%m.%Y %H:%M UTC") if post.scheduled_at else "не задано"
        )
        parts = [
            "📝 <b>Публикация на согласование</b>",
            f"<b>{_escape(post.title or 'Без заголовка')}</b>",
            f"Версия: v{version.version_number}",
            f"Время: {scheduled}",
            "",
            content or "<i>без текста</i>",
            "",
            "Одобрение действует только для этой версии. Изменение текста, "
            "медиа, времени или канала сбросит согласование.",
            f'<a href="{_escape(dashboard_url)}">Открыть в Dashboard</a>',
        ]
        text = "\n".join(parts)
        return text[:MAX_TEXT]
