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
import logging
import re
import secrets
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import (
    AdapterError,
    AdapterResponseError,
    AdapterUnavailable,
    AdapterUncertain,
)
from app.adapters.telegram.base import TelegramBot
from app.core.config import get_settings
from app.domain.media_rights import can_use_in_publication
from app.domain.models import (
    Post,
    PostRevision,
    PostVersion,
    TelegramApprovalMessage,
    TelegramRevisionUpdate,
    User,
)
from app.services.app_settings import AppSettingsError, AppSettingsService
from app.services.auth import get_user_roles, write_audit
from app.services.fact_checks import FactCheckBlocked
from app.services.posts import PostError, PostNotFound, PostService, PostStateError

logger = logging.getLogger("manu.approval_bot")

MAX_TEXT = 3800
MAX_CONTENT = 900
# Подпись к фото в Telegram: лимит на caption (текст карточки режется под него)
MAX_CAPTION = 1024
# Превью в карточке согласования — как альбом публикации (Telegram: до 10)
MAX_PREVIEW_MEDIA = 10


class ApprovalBotError(Exception):
    """Базовая ошибка approval-бота."""


class BotNotConfigured(ApprovalBotError):
    """Нет токена/владельца — работать нельзя (fail-closed)."""


class BotSecurityError(ApprovalBotError):
    """Callback пришёл не от владельца или без прав."""


def _escape(value: str) -> str:
    return html.escape(value, quote=False)


async def approval_recipients(
    session: AsyncSession, owner_telegram_id: int | None
) -> list[tuple[int, bool]]:
    """Получатели карточек согласования: OWNER первым (с правом одобрения),
    затем редакторы (без него)."""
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
        expected_version_id: uuid.UUID | None = None,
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

        if expected_version_id is not None and version.id != expected_version_id:
            raise PostStateError("Версия публикации изменилась")

        try:
            telegram_target = await AppSettingsService(self.session).publishing_target()
        except AppSettingsError:
            telegram_target = None
        token = secrets.token_urlsafe(32)
        text = self._notification_text(post, version, dashboard_url, telegram_target)
        keyboard = self._keyboard(token, dashboard_url, allow_approve=allow_approve)

        message = await self._send_card(chat_id, version, text, keyboard)
        message_id = message.get("message_id")
        if type(message_id) is not int or message_id <= 0:
            raise AdapterUncertain("Telegram не подтвердил message_id")
        row = TelegramApprovalMessage(
            post_id=post.id,
            post_version_id=version.id,
            telegram_target=telegram_target,
            chat_id=chat_id,
            message_id=message_id,
            callback_token=token,
            status="pending",
        )
        self.session.add(row)
        await self.session.flush()
        return row

    # --- Медиа в карточке ------------------------------------------------

    async def _send_card(
        self,
        chat_id: int,
        version: PostVersion,
        text: str,
        keyboard: dict[str, Any],
    ) -> dict[str, Any]:
        """Отправляет карточку согласования: фото + подпись + кнопки либо текст.

        Одно фото — одно сообщение (sendPhoto: caption + inline-кнопки).
        2–10 фото — альбом sendMediaGroup с подписью, кнопки отдельным сообщением
        «👇» (Telegram не поддерживает кнопки в медиагруппе).
        Нет фото или явный отказ — текст. Неопределённая доставка требует сверки.
        """
        paths = (await self._resolve_media_paths(list(version.media_ids or [])))[:MAX_PREVIEW_MEDIA]
        if paths:
            caption, parse_mode = self._caption_text(text)
            try:
                if len(paths) == 1:
                    return await self.bot.send_photo(
                        chat_id,
                        paths[0],
                        caption=caption,
                        parse_mode=parse_mode,
                        reply_markup=keyboard,
                    )
                album = await self.bot.send_media_group(
                    chat_id, paths, caption=caption, parse_mode=parse_mode
                )
                if len(album) != len(paths) or any(
                    not isinstance(item, dict)
                    or type(item.get("message_id")) is not int
                    or item["message_id"] <= 0
                    for item in album
                ):
                    raise AdapterUncertain("Telegram не подтвердил все фото альбома")
            except (AdapterUnavailable, AdapterResponseError) as exc:
                logger.warning(
                    "approval card: фото не отправлено (%s) — шлю текстом", exc, exc_info=True
                )
            else:
                if len(paths) > 1:
                    try:
                        return await self.bot.send_message(chat_id, "👇", reply_markup=keyboard)
                    except Exception as exc:
                        # Альбом уже отправлен: повтор всей карточки создаст дубль.
                        raise AdapterUncertain("Альбом отправлен, кнопки не подтверждены") from exc
        return await self.bot.send_message(chat_id, text, reply_markup=keyboard)

    @staticmethod
    def _caption_text(text: str) -> tuple[str, str | None]:
        """Подпись к фото: (текст, parse_mode). Длинный текст режется безопасно.

        Для обрезки HTML снимается до простого текста (parse_mode=None), чтобы
        не разрезать тег/сущность; в конец добавляется пометка об обрезке.
        """
        if len(text) <= MAX_CAPTION:
            return text, "HTML"
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        mark = "…\n(текст сокращён — полный текст в Dashboard)"
        limit = MAX_CAPTION - len(mark)
        return plain[:limit].rstrip() + mark, None

    async def _resolve_media_paths(self, media_ids: list) -> list[Path]:
        """Локальные пути медиа версии (в порядке media_ids), только существующие файлы."""
        from app.domain.models import MediaAsset
        from app.services.media_storage import build_media_storage

        ids: list[uuid.UUID] = []
        for raw in media_ids:
            try:
                ids.append(uuid.UUID(str(raw)))
            except (ValueError, AttributeError):
                continue
        if not ids:
            return []
        storage = build_media_storage()
        rows = (
            (await self.session.execute(select(MediaAsset).where(MediaAsset.id.in_(ids))))
            .scalars()
            .all()
        )
        by_id = {asset.id: asset for asset in rows}
        paths: list[Path] = []
        for media_id in ids:
            asset = by_id.get(media_id)
            if asset is None or not asset.local_path:
                continue
            try:
                path = storage.resolve(asset.local_path)
            except Exception:
                continue
            allowed, reason = can_use_in_publication(asset.rights_status, has_file=path.is_file())
            if not allowed:
                logger.warning("approval card: медиа %s не показано: %s", media_id, reason)
                continue
            paths.append(path)
        return paths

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
        # The same parent-row lock protects every version/state mutation.
        await posts.get_for_update(notification.post_id)
        await self.session.refresh(notification)
        if notification.status != "pending":
            await self._answer(callback_id, "Уже обработано")
            await self._edit_result(notification, "ℹ️ Уже обработано")
            return {"handled": False, "reason": "already_processed"}
        version = await posts.current_version(notification.post_id)
        if version is None or version.id != notification.post_version_id:
            notification.status = "expired"
            await self.session.flush()
            await self._answer(callback_id, "Версия изменилась")
            await self._edit_result(notification, "⚠️ Версия изменилась — согласование не применено")
            return {"handled": False, "reason": "stale_version"}

        if action == "approve":
            if notification.telegram_target is None:
                notification.status = "expired"
                await self.session.flush()
                await self._answer(callback_id, "Адресат не зафиксирован")
                await self._edit_result(
                    notification,
                    "⚠️ Адресат не зафиксирован — настройте канал, создайте новую версию "
                    "в Dashboard и отправьте на согласование заново",
                )
                return {"handled": False, "reason": "missing_target"}
            before_post = await posts.get(notification.post_id)
            auto_time_assigned = before_post.scheduled_at is None
            try:
                await posts.approve(
                    notification.post_id,
                    user,
                    expected_version_id=notification.post_version_id,
                    expected_telegram_target=notification.telegram_target,
                )
            except FactCheckBlocked as exc:
                # A verification hold is reversible on this exact version.
                await self._answer(callback_id, str(exc))
                return {"handled": False, "reason": "fact_check_required"}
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
                detail={
                    "notification_id": str(notification.id),
                    "telegram_target": notification.telegram_target,
                },
            )
            approved_post = await posts.get(notification.post_id)
            if auto_time_assigned and approved_post.scheduled_at is not None:
                await write_audit(
                    self.session,
                    action="post_auto_scheduled",
                    user_id=user.id,
                    entity="post",
                    entity_id=str(notification.post_id),
                    detail={"scheduled_at": approved_post.scheduled_at.isoformat()},
                )
            result_text = "✅ Публикация одобрена"
            # APPROVED → SCHEDULED: время уже назначено согласованием (автослот
            # выбирается в approve до создания approval) — здесь только переход.
            try:
                await posts.auto_schedule_after_approval(notification.post_id)
            except PostError as exc:
                logger.warning(
                    "автослот: пост %s одобрен, но не запланирован: %s",
                    notification.post_id,
                    exc,
                    exc_info=True,
                )
                result_text = "✅ Публикация одобрена, ⚠️ время не назначено — проверьте расписание"
        elif action == "reject":
            reason = "Отклонено через Telegram"
            try:
                await posts.reject(
                    notification.post_id, user, reason,
                    expected_version_id=notification.post_version_id,
                )
            except PostError as exc:
                notification.status = "expired"
                await self.session.flush()
                await self._answer(callback_id, "Не удалось отклонить")
                await self._edit_result(notification, f"⚠️ {_escape(str(exc))}")
                return {"handled": False, "reason": "state_error"}
            notification.status = "rejected"
            await write_audit(
                self.session,
                action="telegram_reject",
                user_id=user.id,
                entity="post",
                entity_id=str(notification.post_id),
                detail={"notification_id": str(notification.id), "reason": reason},
            )
            result_text = "❌ Публикация отклонена"
        elif action == "revise":
            # Полный цикл доработки: статус REVISION + открытый запрос PostRevision,
            # затем бот просит комментарий (что исправить) следующим сообщением.
            reason = "Возвращено на доработку через Telegram"
            try:
                await posts.request_revision(
                    notification.post_id, user,
                    expected_version_id=notification.post_version_id,
                )
            except PostError as exc:
                notification.status = "expired"
                await self.session.flush()
                await self._answer(callback_id, "Не удалось вернуть на доработку")
                await self._edit_result(notification, f"⚠️ {_escape(str(exc))}")
                return {"handled": False, "reason": "state_error"}
            notification.status = "revised"
            await write_audit(
                self.session,
                action="telegram_revise",
                user_id=user.id,
                entity="post",
                entity_id=str(notification.post_id),
                detail={"notification_id": str(notification.id), "reason": reason},
            )
            result_text = "↩️ Возвращено на доработку"
        else:
            await self._answer(callback_id, "Неизвестное действие")
            return {"handled": False, "reason": "unknown_action"}

        notification.responded_by_user_id = user.id
        notification.responded_at = datetime.now(UTC)
        await self.session.flush()

        await self._answer(callback_id, result_text)
        edit_error = await self._edit_result(notification, result_text)
        if action == "revise":
            # Отдельное сообщение: ждём текстовый комментарий ревьюера.
            await self._ask_revision_comment(notification)
        result: dict[str, Any] = {
            "handled": True,
            "action": action,
            "post_id": str(notification.post_id),
        }
        if edit_error:
            result["edit_error"] = edit_error
        return result

    # --- Комментарий к доработке -----------------------------------------

    async def handle_text_update(
        self,
        update: dict[str, Any],
        *,
        allowed_user_ids: set[int] | None = None,
        bot_scope: str = "default",
    ) -> dict[str, Any]:
        """Текст от участника редакции → комментарий к последнему открытому
        запросу доработки, который он сам создал (кнопка «На доработку»).

        Если у пользователя нет открытого запроса, сообщение игнорируется:
        бот не перехватывает обычную переписку.
        """
        message = update.get("message")
        if not isinstance(message, dict):
            return {"handled": False, "reason": "no_message"}
        text = str(message.get("text") or "").strip()
        if not text or text.startswith("/"):
            return {"handled": False, "reason": "not_comment"}

        from_data = message.get("from") or {}
        from_id = int(from_data.get("id") or 0)
        if from_id not in set(allowed_user_ids or set()):
            return {"handled": False, "reason": "not_allowed"}

        user = await self.session.scalar(select(User).where(User.telegram_user_id == from_id))
        if user is None or not user.is_active:
            return {"handled": False, "reason": "unknown_user"}

        if not {"OWNER", "EDITOR"}.intersection(await get_user_roles(self.session, user.id)):
            return {"handled": False, "reason": "not_editor"}

        # A receipt is committed together with the comment and queue job.
        # Redelivery cannot attach the same text to a later revision.
        update_id = update.get("update_id")
        if type(update_id) is not int or update_id < 0:
            return {"handled": False, "reason": "invalid_update_id"}
        receipt = await self.session.scalar(
            insert(TelegramRevisionUpdate)
            .values(bot_scope=bot_scope, update_id=update_id)
            .on_conflict_do_nothing()
            .returning(TelegramRevisionUpdate.update_id)
        )
        if receipt is None:
            return {"handled": False, "reason": "duplicate_update"}

        post = await self.session.scalar(
            select(Post)
            .join(PostRevision, PostRevision.post_id == Post.id)
            .where(
                Post.status == "REVISION",
                PostRevision.status == "open",
                PostRevision.requested_by_id == user.id,
            )
            .order_by(PostRevision.created_at.desc())
            .limit(1)
        )
        if post is None:
            return {"handled": False, "reason": "no_open_revision"}

        from app.services.auto_rework import enqueue_rework, latest_rework_job

        service = PostService(self.session)
        post = await service.get_for_update(post.id)
        if post.status != "REVISION":
            return {"handled": False, "reason": "no_open_revision"}
        revision = await service.open_revision(post.id, requested_by_id=user.id)
        if revision is None:
            return {"handled": False, "reason": "no_open_revision"}
        prior_job = await latest_rework_job(self.session, post.id, revision_id=revision.id)
        if prior_job is not None or revision.comment:
            return {"handled": False, "reason": "comment_already_saved"}

        # «—» / «-» = явный запрос на доработку без замечаний.
        skip_comment = text in {"-", "—", "–"}
        if not skip_comment:
            revision = await service.add_revision_comment(post.id, text, requested_by_id=user.id)
            if revision is None:
                return {"handled": False, "reason": "no_open_revision"}
        await write_audit(
            self.session,
            action="revision_comment",
            user_id=user.id,
            entity="post",
            entity_id=str(post.id),
            detail={"revision_id": str(revision.id), "update_id": update_id},
        )
        job, _ = await enqueue_rework(self.session, post.id, user, automatic=True)
        info = (
            "Комментарий к доработке сохранён."
            if not skip_comment else "Запрос без комментария сохранён."
        )
        info += (
            "\nAI-доработка поставлена в очередь; после выполнения новая версия придёт "
            "на согласование."
            if job.status in {"queued", "running"}
            else f"\n{_escape(job.error or 'AI-доработка не запущена')}. Доступно в Dashboard."
        )
        return {
            "handled": True,
            "action": "revision_comment",
            "post_id": str(post.id),
            "rework_status": job.status,
            "reply_text": info,
            "reply_chat_id": (message.get("chat") or {}).get("id"),
        }

    async def confirm_text_update(self, result: dict[str, Any]) -> None:
        """Only call after a successful caller COMMIT. Best effort, never rerun AI."""
        chat_id, text = result.get("reply_chat_id"), result.get("reply_text")
        if self.bot is None or chat_id is None or not text:
            return
        try:
            await self.bot.send_message(int(chat_id), text)
        except Exception as exc:
            logger.warning("revision acknowledgement failed: %s", type(exc).__name__)

    # --- Вспомогательное ------------------------------------------------

    async def _ask_revision_comment(self, notification: TelegramApprovalMessage) -> None:
        """Просит ревьюера прислать комментарий одним сообщением."""
        if self.bot is None:
            return
        try:
            await self.bot.send_message(
                notification.chat_id,
                "✏️ <b>Что исправить?</b>\n"
                "Отправьте комментарий одним сообщением в этот чат — AI-доработка "
                "будет поставлена в очередь, новая версия вернётся на согласование. "
                "Если замечаний нет — отправьте «—»: AI просто переформатирует текст.",
            )
        except AdapterError:
            # Подсказка не критична: запрос на доработку уже создан
            return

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
        except AdapterResponseError:
            # Фото-сообщение: у него caption, а не text — editMessageText даёт 400.
            try:
                await self.bot.edit_message_caption(
                    notification.chat_id,
                    notification.message_id,
                    caption=title,
                    reply_markup={"inline_keyboard": []},
                )
            except AdapterError as exc:
                return str(exc)
        except AdapterError as exc:
            return str(exc)
        return None

    def _notification_text(
        self, post: Post, version: PostVersion, dashboard_url: str,
        telegram_target: str | None = None,
    ) -> str:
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
            f"Адресат: {_escape(telegram_target or 'не настроен')}",
            f"Время: {scheduled}",
        ]
        if version.fact_check_status == "blocked":
            parts.append("Фактчек: заблокирован — нужна ручная сверка")
        elif version.fact_check_status == "passed":
            parts.append("Фактчек: ручная проверка записана")
        elif get_settings().fact_check_required:
            parts.append("Фактчек: требуется проверка в Dashboard")
        else:
            parts.append("Фактчек: обязательная проверка отключена")
        if post.revision_round:
            note = _escape((post.revision_comment or "").strip() or "без комментария")
            parts.append(f"↩️ Доработка, раунд {post.revision_round}: {note}")
        parts += [
            "",
            content or "<i>без текста</i>",
            "",
            "Одобрение действует только для этой версии. Изменение текста, "
            "медиа, времени или канала сбросит согласование.",
            f'<a href="{_escape(dashboard_url)}">Открыть в Dashboard</a>',
        ]
        text = "\n".join(parts)
        return text[:MAX_TEXT]
