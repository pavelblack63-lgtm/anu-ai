"""Публикации, версии и approval-движок (Этап 7).

Критические инварианты (§6.10, §17):
  * версии неизменяемы — редактирование создаёт новую версию;
  * content_hash фиксирует текст, entities и медиа;
  * согласование привязано к версии, каналу и времени;
  * изменение контента/медиа/даты/канала аннулирует активное согласование;
  * публиковать можно только APPROVED/SCHEDULED с активным approval
    и совпадающими hash/каналом/временем;
  * согласовывать может только OWNER.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Approval, Channel, Post, PostVersion, User
from app.services.auth import get_user_roles

DRAFT = "DRAFT"
IN_REVIEW = "IN_REVIEW"
APPROVED = "APPROVED"
SCHEDULED = "SCHEDULED"
PUBLISHING = "PUBLISHING"
PUBLISHED = "PUBLISHED"
REJECTED = "REJECTED"
FAILED = "FAILED"
CANCELLED = "CANCELLED"
IDEA = "IDEA"

POST_STATUSES = {
    IDEA,
    DRAFT,
    IN_REVIEW,
    APPROVED,
    SCHEDULED,
    PUBLISHING,
    PUBLISHED,
    REJECTED,
    FAILED,
    CANCELLED,
}

# Статусы, в которых редактировать контент нельзя
READONLY_STATUSES = {PUBLISHED, PUBLISHING, CANCELLED}
# Статусы, из которых разрешено публиковать
PUBLISHABLE_STATUSES = {APPROVED, SCHEDULED}


class PostError(Exception):
    """Базовая ошибка публикаций."""


class PostNotFound(PostError):
    pass


class PostStateError(PostError):
    pass


class PublishBlocked(PostError):
    """Публикация запрещена (нет approval / hash не совпал / статус)."""


class ApprovalPermissionError(PostError):
    """Согласовать может только OWNER."""


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def compute_content_hash(
    *,
    title: str,
    content: str,
    telegram_entities: list | None,
    media_ids: list | None,
) -> str:
    """Канонический SHA-256 контента версии."""
    payload = {
        "title": title or "",
        "content": content or "",
        "entities": telegram_entities or [],
        "media_ids": sorted(str(item) for item in (media_ids or [])),
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def apply_signature(content: str, signature: str | None) -> str:
    """Добавляет подпись канала к тексту идемпотентно.

    Подпись входит в версию поста, поэтому approval и content_hash
    считаются уже по финальному тексту (нельзя дописывать при публикации).
    """
    body = (content or "").rstrip()
    sig = (signature or "").strip()
    if not sig:
        return content
    if body.endswith(sig):
        return body
    if not body:
        return sig
    return f"{body}\n\n{sig}"


class PostService:
    """Управление публикациями и согласованием."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Чтение ---------------------------------------------------------

    async def get(self, post_id: uuid.UUID) -> Post:
        post = await self.session.scalar(select(Post).where(Post.id == post_id))
        if post is None:
            raise PostNotFound("Публикация не найдена")
        return post

    async def current_version(self, post_id: uuid.UUID) -> PostVersion | None:
        return await self.session.scalar(
            select(PostVersion)
            .where(PostVersion.post_id == post_id)
            .order_by(PostVersion.version_number.desc())
            .limit(1)
        )

    async def list_versions(self, post_id: uuid.UUID) -> list[PostVersion]:
        rows = await self.session.execute(
            select(PostVersion)
            .where(PostVersion.post_id == post_id)
            .order_by(PostVersion.version_number)
        )
        return list(rows.scalars().all())

    async def active_approval(self, post_id: uuid.UUID) -> Approval | None:
        return await self.session.scalar(
            select(Approval)
            .where(Approval.post_id == post_id, Approval.status == "active")
            .limit(1)
        )

    # --- Создание и версии ---------------------------------------------

    async def create(
        self,
        *,
        channel_id: uuid.UUID,
        title: str,
        content: str,
        telegram_entities: list | None = None,
        editor_doc: dict | None = None,
        media_ids: list | None = None,
        scheduled_at: datetime | None = None,
        rubric_id: uuid.UUID | None = None,
        segment_id: uuid.UUID | None = None,
        created_by_id: uuid.UUID | None = None,
    ) -> tuple[Post, PostVersion]:
        channel = await self.session.scalar(select(Channel).where(Channel.id == channel_id))
        if channel is None:
            raise PostNotFound("Канал не найден")

        content = apply_signature(content, channel.signature)

        post = Post(
            channel_id=channel_id,
            rubric_id=rubric_id,
            segment_id=segment_id,
            title=title,
            status=DRAFT,
            scheduled_at=_utc(scheduled_at),
            created_by_id=created_by_id,
        )
        self.session.add(post)
        await self.session.flush()

        version = self._new_version(
            post=post,
            version_number=1,
            title=title,
            content=content,
            telegram_entities=telegram_entities,
            editor_doc=editor_doc,
            media_ids=media_ids,
            created_by_id=created_by_id,
        )
        self.session.add(version)
        await self.session.flush()
        return post, version

    def _new_version(
        self,
        *,
        post: Post,
        version_number: int,
        title: str,
        content: str,
        telegram_entities: list | None,
        editor_doc: dict | None,
        media_ids: list | None,
        created_by_id: uuid.UUID | None,
    ) -> PostVersion:
        return PostVersion(
            post_id=post.id,
            version_number=version_number,
            title=title,
            content=content,
            telegram_entities=telegram_entities,
            editor_doc=editor_doc,
            media_ids=media_ids,
            content_hash=compute_content_hash(
                title=title,
                content=content,
                telegram_entities=telegram_entities,
                media_ids=media_ids,
            ),
            created_by_id=created_by_id,
        )

    async def update_content(
        self,
        post_id: uuid.UUID,
        *,
        title: str | None = None,
        content: str | None = None,
        telegram_entities: list | None = None,
        editor_doc: dict | None = None,
        media_ids: list | None = None,
        created_by_id: uuid.UUID | None = None,
    ) -> tuple[Post, PostVersion]:
        """Создаёт новую версию и аннулирует согласование."""
        post = await self.get(post_id)
        if post.status in READONLY_STATUSES:
            raise PostStateError(f"Нельзя редактировать публикацию в статусе {post.status}")

        current = await self.current_version(post_id)
        next_number = (current.version_number + 1) if current else 1
        new_title = title if title is not None else (current.title if current else "")
        new_content = content if content is not None else (current.content if current else "")
        new_entities = (
            telegram_entities
            if telegram_entities is not None
            else (current.telegram_entities if current else None)
        )
        new_editor_doc = (
            editor_doc if editor_doc is not None else (current.editor_doc if current else None)
        )
        new_media = media_ids if media_ids is not None else (current.media_ids if current else None)

        channel = await self.session.scalar(select(Channel).where(Channel.id == post.channel_id))
        new_content = apply_signature(new_content, channel.signature if channel else None)

        await self._invalidate(post_id, "Изменён контент публикации")
        version = self._new_version(
            post=post,
            version_number=next_number,
            title=new_title,
            content=new_content,
            telegram_entities=new_entities,
            editor_doc=new_editor_doc,
            media_ids=new_media,
            created_by_id=created_by_id,
        )
        self.session.add(version)
        post.title = new_title
        # Любое редактирование возвращает в DRAFT и требует нового согласования
        post.status = DRAFT
        await self.session.flush()
        return post, version

    # --- Жизненный цикл -------------------------------------------------

    async def submit(self, post_id: uuid.UUID) -> Post:
        post = await self.get(post_id)
        if post.status not in {DRAFT, REJECTED, IDEA}:
            raise PostStateError(
                f"Отправить на согласование можно из DRAFT/REJECTED, а не {post.status}"
            )
        if await self.current_version(post_id) is None:
            raise PostStateError("У публикации нет версии")
        post.status = IN_REVIEW
        await self.session.flush()
        
        # Автоматически отправляем уведомление в Telegram
        try:
            from app.adapters.telegram.http_bot import HttpTelegramBot
            from app.services.app_settings import AppSettingsService
            from app.services.approval_bot import ApprovalBotService
            from app.db.session import get_session_factory
            
            resolved = await AppSettingsService(self.session).telegram()
            if resolved.bot_token and resolved.owner_user_id:
                bot = HttpTelegramBot(resolved.bot_token, timeout=30)
                try:
                    service = ApprovalBotService(self.session, bot)
                    # Отправляем владельцу
                    if resolved.owner_user_id:
                        await service.notify_post(
                            post_id,
                            chat_id=resolved.owner_user_id,
                            dashboard_url=resolved.dashboard_url or "",
                            allow_approve=True,
                        )
                except Exception as e:
                    # Логируем ошибку, но не прерываем процесс согласования
                    logger.warning(f"Failed to send Telegram notification for post {post_id}: {e}")
        except Exception as e:
            logger.warning(f"Failed to send Telegram notification for post {post_id}: {e}")
        
        return post

    async def approve(self, post_id: uuid.UUID, actor: User) -> Approval:
        await self._assert_owner(actor)
        post = await self.get(post_id)
        if post.status != IN_REVIEW:
            raise PostStateError(f"Согласовать можно только IN_REVIEW, а не {post.status}")
        version = await self.current_version(post_id)
        if version is None:
            raise PostStateError("У публикации нет версии")

        await self._invalidate(post_id, "Создано новое согласование")
        approval = Approval(
            post_id=post.id,
            post_version_id=version.id,
            approved_by_id=actor.id,
            content_hash=version.content_hash,
            channel_id=post.channel_id,
            scheduled_at=_utc(post.scheduled_at),
            status="active",
        )
        self.session.add(approval)
        post.status = APPROVED
        await self.session.flush()
        return approval

    async def reject(self, post_id: uuid.UUID, actor: User, reason: str | None = None) -> Post:
        await self._assert_owner(actor)
        post = await self.get(post_id)
        if post.status != IN_REVIEW:
            raise PostStateError(f"Отклонить можно только IN_REVIEW, а не {post.status}")
        await self._invalidate(post_id, reason or "Публикация отклонена владельцем")
        post.status = REJECTED
        await self.session.flush()
        return post

    async def set_schedule(self, post_id: uuid.UUID, when: datetime) -> Post:
        """Задаёт время. Если публикация была одобрена — согласование аннулируется."""
        post = await self.get(post_id)
        if post.status in READONLY_STATUSES:
            raise PostStateError(f"Нельзя менять время в статусе {post.status}")

        if post.status in {APPROVED, SCHEDULED}:
            await self._invalidate(post_id, "Изменено запланированное время")
            post.status = DRAFT
        post.scheduled_at = _utc(when)
        await self.session.flush()
        return post

    async def mark_scheduled(self, post_id: uuid.UUID) -> Post:
        """APPROVED → SCHEDULED, если согласование действительно.

        Время не меняется: иначе approval был бы аннулирован.
        """
        approval = await self.assert_publishable(post_id)
        post = await self.get(post_id)
        if post.scheduled_at is None:
            raise PostStateError("Не задано время публикации")
        if post.status != APPROVED:
            raise PostStateError(f"Ожидался APPROVED, а не {post.status}")
        if approval.status != "active":  # pragma: no cover - защита
            raise PublishBlocked("Согласование неактивно")
        post.status = SCHEDULED
        await self.session.flush()
        return post

    async def cancel(self, post_id: uuid.UUID) -> Post:
        post = await self.get(post_id)
        if post.status in {PUBLISHED, PUBLISHING}:
            raise PostStateError(f"Нельзя отменить публикацию в статусе {post.status}")
        await self._invalidate(post_id, "Публикация отменена")
        post.status = CANCELLED
        await self.session.flush()
        return post

    # --- Проверка перед публикацией (используется Этапом 9) -------------

    async def assert_publishable(self, post_id: uuid.UUID) -> Approval:
        """Проверяет все условия публикации. Бросает PublishBlocked."""
        post = await self.get(post_id)
        if post.status not in PUBLISHABLE_STATUSES:
            raise PublishBlocked(f"Статус {post.status} не допускает публикацию")

        version = await self.current_version(post_id)
        if version is None:
            raise PublishBlocked("У публикации нет версии")

        recomputed_hash = compute_content_hash(
            title=version.title,
            content=version.content,
            telegram_entities=version.telegram_entities,
            media_ids=version.media_ids,
        )
        if version.content_hash != recomputed_hash:
            raise PublishBlocked("Содержимое версии не совпадает с сохранённым content_hash")

        approval = await self.active_approval(post_id)
        if approval is None:
            raise PublishBlocked("Нет активного согласования")

        if approval.post_version_id != version.id:
            raise PublishBlocked("Согласована другая версия публикации")
        if approval.content_hash != version.content_hash:
            raise PublishBlocked("Хэш контента не совпадает с согласованным")
        if approval.channel_id != post.channel_id:
            raise PublishBlocked("Канал изменился после согласования")
        if _utc(approval.scheduled_at) != _utc(post.scheduled_at):
            raise PublishBlocked("Время публикации изменилось после согласования")

        return approval

    async def publish_check(self, post_id: uuid.UUID) -> tuple[bool, str]:
        try:
            await self.assert_publishable(post_id)
        except PostError as exc:
            return False, str(exc)
        return True, "Публикация разрешена"

    # --- Внутреннее -----------------------------------------------------

    async def _invalidate(self, post_id: uuid.UUID, reason: str) -> None:
        await self.session.execute(
            update(Approval)
            .where(Approval.post_id == post_id, Approval.status == "active")
            .values(
                status="invalidated",
                invalidated_reason=reason,
                invalidated_at=datetime.now(UTC),
            )
        )

    async def _assert_owner(self, actor: User) -> None:
        roles = await get_user_roles(self.session, actor.id)
        if "OWNER" not in roles:
            raise ApprovalPermissionError("Согласование доступно только OWNER")


def post_to_dict(post: Post) -> dict[str, Any]:
    """Безопасное представление публикации для API."""
    return {
        "id": post.id,
        "channel_id": post.channel_id,
        "rubric_id": post.rubric_id,
        "segment_id": post.segment_id,
        "title": post.title,
        "status": post.status,
        "scheduled_at": post.scheduled_at,
        "created_by_id": post.created_by_id,
        "created_at": post.created_at,
        "updated_at": post.updated_at,
    }
