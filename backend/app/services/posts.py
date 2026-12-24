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
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domain.models import Approval, Channel, Post, PostRevision, PostVersion, User
from app.services.app_settings import AppSettingsError, AppSettingsService, normalize_publish_target
from app.services.auth import get_user_roles

logger = logging.getLogger(__name__)

# Ключ advisory-lock выбора автослота (pg_advisory_xact_lock)
SLOT_LOCK_KEY = 0x4D414E55

DRAFT = "DRAFT"
IN_REVIEW = "IN_REVIEW"
REVISION = "REVISION"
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
    REVISION,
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


SLOT_CONFLICT_WINDOW = timedelta(minutes=45)


def parse_auto_slots(raw: str) -> list[tuple[int, int]]:
    """«10:00,13:00» → [(10, 0), (13, 0)]; некорректные значения пропускаются."""
    slots: set[tuple[int, int]] = set()
    for chunk in (raw or "").split(","):
        chunk = chunk.strip()
        if ":" not in chunk:
            continue
        hours, _, minutes = chunk.partition(":")
        try:
            hour, minute = int(hours), int(minutes)
        except ValueError:
            continue
        if 0 <= hour < 24 and 0 <= minute < 60:
            slots.add((hour, minute))
    return sorted(slots)


def next_slot_utc(
    now: datetime,
    slots: list[tuple[int, int]],
    tz: ZoneInfo,
    min_lead: timedelta,
    busy: set[datetime],
) -> datetime | None:
    """Ближайший слот сетки (локальное время tz) не раньше now + min_lead."""
    if not slots:
        return None
    earliest = now + min_lead
    local_now = now.astimezone(tz)
    for day_offset in range(14):
        day = local_now.date() + timedelta(days=day_offset)
        for hour, minute in slots:
            local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
            candidate = local.astimezone(UTC)
            if candidate < earliest:
                continue
            if any(abs(candidate - taken) < SLOT_CONFLICT_WINDOW for taken in busy):
                continue
            return candidate
    return None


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

    async def get_for_update(self, post_id: uuid.UUID) -> Post:
        """Serialize state transitions and refresh even an already-loaded ORM object."""
        post = await self.session.scalar(
            select(Post).where(Post.id == post_id).with_for_update()
            .execution_options(populate_existing=True)
        )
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

    async def _review_version(
        self, post_id: uuid.UUID, expected_version_id: uuid.UUID | None
    ) -> PostVersion:
        version = await self.current_version(post_id)
        if version is None:
            raise PostStateError("У публикации нет версии")
        if expected_version_id is not None and version.id != expected_version_id:
            raise PostStateError("Версия изменилась — требуется новое согласование")
        return version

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
        post = await self.get_for_update(post_id)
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
        # Любое редактирование требует нового согласования. Публикация на доработке
        # остаётся в REVISION, пока редактор не отправит её на согласование заново.
        if post.status != REVISION:
            post.status = DRAFT
        await self.session.flush()
        return post, version

    # --- Жизненный цикл -------------------------------------------------

    async def submit(self, post_id: uuid.UUID) -> Post:
        post = await self.get_for_update(post_id)
        if post.status not in {DRAFT, REJECTED, IDEA, REVISION}:
            raise PostStateError(
                f"Отправить на согласование можно из DRAFT/REJECTED/REVISION, а не {post.status}"
            )
        version = await self.current_version(post_id)
        if version is None:
            raise PostStateError("У публикации нет версии")
        if post.status == REVISION:
            # Доработка завершена: закрываем открытые запросы и фиксируем,
            # какая версия их закрыла.
            await self._close_revisions(post_id, version.id)
        post.status = IN_REVIEW
        await self.session.flush()

        # Уведомление модерации — через transactional outbox: событие
        # коммитится вместе с IN_REVIEW, отправляет отдельный воркер после commit.
        from app.services.notification_outbox import enqueue_review_notifications

        await enqueue_review_notifications(self.session, post=post, version=version)
        return post

    async def request_revision(
        self,
        post_id: uuid.UUID,
        actor: User,
        comment: str | None = None,
        *,
        expected_version_id: uuid.UUID | None = None,
    ) -> Post:
        """Возвращает публикацию на доработку (OWNER или EDITOR).

        Согласование аннулируется, статус → REVISION, создаётся открытый
        запрос `PostRevision` с комментарием ревьюера. Текущая версия не
        меняется: результат доработки — новая версия (редактор или AI).
        """
        await self._assert_editor(actor)
        post = await self.get_for_update(post_id)
        if post.status != IN_REVIEW:
            raise PostStateError(f"Вернуть на доработку можно только IN_REVIEW, а не {post.status}")
        version = await self._review_version(post_id, expected_version_id)

        note = (comment or "").strip() or None
        await self._invalidate(
            post_id,
            f"Возвращено на доработку: {note}" if note else "Возвращено на доработку",
        )
        post.status = REVISION
        post.revision_comment = note
        post.revision_requested_at = datetime.now(UTC)
        post.revision_requested_by_id = actor.id
        post.revision_round = (post.revision_round or 0) + 1
        self.session.add(
            PostRevision(
                post_id=post.id,
                post_version_id=version.id,
                requested_by_id=actor.id,
                comment=note,
                status="open",
            )
        )
        await self.session.flush()
        return post

    async def open_revision(
        self, post_id: uuid.UUID, *, requested_by_id: uuid.UUID | None = None
    ) -> PostRevision | None:
        stmt = select(PostRevision).where(
            PostRevision.post_id == post_id, PostRevision.status == "open"
        )
        if requested_by_id is not None:
            stmt = stmt.where(PostRevision.requested_by_id == requested_by_id)
        stmt = stmt.order_by(PostRevision.created_at.desc()).limit(1)
        stmt = stmt.execution_options(populate_existing=True)
        return await self.session.scalar(stmt)

    async def add_revision_comment(
        self, post_id: uuid.UUID, comment: str, *, requested_by_id: uuid.UUID | None = None
    ) -> PostRevision | None:
        """Дописывает комментарий к открытому запросу доработки."""
        text = (comment or "").strip()
        if not text:
            return None
        post = await self.get_for_update(post_id)
        if post.status != REVISION:
            return None
        revision = await self.open_revision(post_id, requested_by_id=requested_by_id)
        if revision is None or revision.comment:
            # Комментарий одноразовый: первое сообщение после «На доработку».
            # Иначе поздние сообщения в чат перезаписали бы задачу ревьюера.
            return None
        revision.comment = text[:2000]
        post.revision_comment = revision.comment
        await self.session.flush()
        return revision

    async def list_revisions(self, post_id: uuid.UUID) -> list[PostRevision]:
        rows = await self.session.execute(
            select(PostRevision)
            .where(PostRevision.post_id == post_id)
            .order_by(PostRevision.created_at.desc())
        )
        return list(rows.scalars().all())

    async def approve(
        self,
        post_id: uuid.UUID,
        actor: User,
        *,
        expected_version_id: uuid.UUID | None = None,
        expected_telegram_target: str | None = None,
    ) -> Approval:
        await self._assert_owner(actor)
        post = await self.get_for_update(post_id)
        if post.status != IN_REVIEW:
            raise PostStateError(f"Согласовать можно только IN_REVIEW, а не {post.status}")
        version = await self._review_version(post_id, expected_version_id)
        from app.services.fact_checks import assert_fact_check

        await assert_fact_check(self.session, version)
        try:
            telegram_target = await AppSettingsService(self.session).publishing_target()
            expected_target = (
                normalize_publish_target(expected_telegram_target)
                if expected_telegram_target is not None
                else None
            )
        except AppSettingsError as exc:
            raise PostStateError(str(exc)) from exc

        if expected_target is not None and telegram_target != expected_target:
            raise PostStateError(
                "Адресат Telegram изменился — создайте новую версию в Dashboard и согласуйте заново"
            )

        await self._invalidate(post_id, "Создано новое согласование")
        # Автослот: пост без времени получает ближайший слот сетки ещё до
        # создания approval, чтобы approval.scheduled_at совпал с post.scheduled_at.
        if post.scheduled_at is None and get_settings().auto_schedule_enabled:
            post.scheduled_at = await self.next_auto_slot()
        approval = Approval(
            post_id=post.id,
            post_version_id=version.id,
            approved_by_id=actor.id,
            content_hash=version.content_hash,
            channel_id=post.channel_id,
            telegram_target=telegram_target,
            scheduled_at=_utc(post.scheduled_at),
            status="active",
        )
        self.session.add(approval)
        post.status = APPROVED
        await self.session.flush()
        return approval

    async def reject(
        self,
        post_id: uuid.UUID,
        actor: User,
        reason: str | None = None,
        *,
        expected_version_id: uuid.UUID | None = None,
    ) -> Post:
        await self._assert_owner(actor)
        post = await self.get_for_update(post_id)
        if post.status != IN_REVIEW:
            raise PostStateError(f"Отклонить можно только IN_REVIEW, а не {post.status}")
        await self._review_version(post_id, expected_version_id)
        await self._invalidate(post_id, reason or "Публикация отклонена владельцем")
        post.status = REJECTED
        await self.session.flush()
        return post

    async def set_schedule(self, post_id: uuid.UUID, when: datetime) -> Post:
        """Задаёт время. Если публикация была одобрена — согласование аннулируется."""
        post = await self.get_for_update(post_id)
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
        post = await self.get_for_update(post_id)
        approval = await self.assert_publishable(post_id, require_target=False)
        if post.scheduled_at is None:
            raise PostStateError("Не задано время публикации")
        if post.status != APPROVED:
            raise PostStateError(f"Ожидался APPROVED, а не {post.status}")
        if approval.status != "active":  # pragma: no cover - защита
            raise PublishBlocked("Согласование неактивно")
        post.status = SCHEDULED
        await self.session.flush()
        return post

    async def busy_slots(self, now: datetime) -> set[datetime]:
        """Занятые слоты: время будущих SCHEDULED/PUBLISHING/APPROVED постов."""
        rows = (
            (
                await self.session.execute(
                    select(Post.scheduled_at).where(
                        Post.status.in_({SCHEDULED, PUBLISHING, APPROVED}),
                        Post.scheduled_at.is_not(None),
                        Post.scheduled_at >= now - SLOT_CONFLICT_WINDOW,
                    )
                )
            )
            .scalars()
            .all()
        )
        return {_utc(value) for value in rows if value is not None}

    async def next_auto_slot(self, now: datetime | None = None) -> datetime:
        """Ближайший свободный слот из настроек AUTO_SCHEDULE_* (UTC).

        Сериализует выбор слота транзакционным advisory-lock PostgreSQL:
        два одновременных approve не могут получить одно и то же время.
        """
        settings = get_settings()
        current = _utc(now or datetime.now(UTC))
        bind = self.session.get_bind()
        if bind is not None and getattr(bind.dialect, "name", "") == "postgresql":
            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": SLOT_LOCK_KEY}
            )
        candidate = next_slot_utc(
            current,
            parse_auto_slots(settings.auto_schedule_slots),
            ZoneInfo(settings.auto_schedule_timezone),
            timedelta(minutes=settings.auto_schedule_min_lead_minutes),
            await self.busy_slots(current),
        )
        if candidate is None:
            raise PostStateError("Нет свободных слотов для автопланирования")
        return candidate

    async def auto_schedule_after_approval(self, post_id: uuid.UUID) -> Post:
        """APPROVED → SCHEDULED, если время уже зафиксировано согласованием.

        Инвариант approval: время согласования не меняется после одобрения.
        Слот без времени выбирается в approve() ДО создания approval (там
        post.scheduled_at и approval.scheduled_at получают одно значение).
        Пост без времени (автослот выключен/старые данные) остаётся APPROVED.
        """
        post = await self.get_for_update(post_id)
        if post.scheduled_at is None:
            logger.warning("автослот: пост %s одобрен без времени — остаётся APPROVED", post_id)
            return post
        return await self.mark_scheduled(post_id)

    async def cancel(self, post_id: uuid.UUID) -> Post:
        post = await self.get_for_update(post_id)
        if post.status in {PUBLISHED, PUBLISHING}:
            raise PostStateError(f"Нельзя отменить публикацию в статусе {post.status}")
        await self._invalidate(post_id, "Публикация отменена")
        await self.session.execute(
            update(PostRevision)
            .where(PostRevision.post_id == post_id, PostRevision.status == "open")
            .values(status="cancelled", addressed_at=datetime.now(UTC))
        )
        post.status = CANCELLED
        await self.session.flush()
        return post

    # --- Проверка перед публикацией (используется Этапом 9) -------------

    async def assert_publishable(
        self, post_id: uuid.UUID, *, telegram_target: str | None = None,
        require_target: bool = True,
    ) -> Approval:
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

        from app.services.fact_checks import assert_fact_check

        await assert_fact_check(self.session, version)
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

        if require_target:
            try:
                current_target = (
                    normalize_publish_target(telegram_target)
                    if telegram_target is not None
                    else await AppSettingsService(self.session).publishing_target()
                )
            except AppSettingsError as exc:
                raise PublishBlocked(str(exc)) from exc
            if not approval.telegram_target:
                raise PublishBlocked("Адресат не зафиксирован при согласовании — согласуйте заново")
            if current_target != approval.telegram_target:
                raise PublishBlocked("Адресат Telegram изменился — согласуйте заново")

        return approval

    async def publish_check(self, post_id: uuid.UUID) -> tuple[bool, str]:
        try:
            await self.assert_publishable(post_id)
        except PostError as exc:
            return False, str(exc)
        return True, "Публикация разрешена"

    # --- Внутреннее -----------------------------------------------------

    async def _close_revisions(self, post_id: uuid.UUID, version_id: uuid.UUID) -> None:
        """Закрывает открытые запросы доработки: их закрыла эта версия."""
        await self.session.execute(
            update(PostRevision)
            .where(PostRevision.post_id == post_id, PostRevision.status == "open")
            .values(
                status="addressed",
                addressed_at=datetime.now(UTC),
                addressed_version_id=version_id,
            )
        )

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

    async def _assert_editor(self, actor: User) -> None:
        roles = set(await get_user_roles(self.session, actor.id))
        if not roles & {"OWNER", "EDITOR"}:
            raise ApprovalPermissionError("Доработка доступна только OWNER или EDITOR")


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
        "revision_comment": post.revision_comment,
        "revision_requested_at": post.revision_requested_at,
        "revision_requested_by_id": post.revision_requested_by_id,
        "revision_round": post.revision_round,
        "created_by_id": post.created_by_id,
        "created_at": post.created_at,
        "updated_at": post.updated_at,
    }
