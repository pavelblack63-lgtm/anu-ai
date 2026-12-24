"""Publishing Engine (Этап 9).

Единственный кодовый путь публикации в Telegram.

Перед отправкой:
  1. `PostService.assert_publishable` — статус, активный approval,
     совпадение версии/hash/канала/времени;
  2. проверка прав на каждое медиа (fail-closed);
  3. задача `PublishJob` с уникальностью `(post_id, content_hash)`.

Обработка результата:
  * успех → PUBLISHED + message_id;
  * определённый отказ 4xx → job failed, пост возвращается в APPROVED
    (можно повторить);
  * таймаут/5xx/обрыв → результат неизвестен: job needs_review,
    пост остаётся PUBLISHING, слепой повтор запрещён;
  * ручная сверка через `resolve()`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import (
    AdapterResponseError,
    AdapterTimeout,
    AdapterUnavailable,
    AdapterUncertain,
)
from app.adapters.storage.base import StorageAdapter
from app.adapters.telegram.publisher import TelegramPublisher
from app.core.config import get_settings
from app.domain.models import MediaAsset, Post, PublishJob
from app.services.auth import write_audit
from app.services.media_library import MediaLibraryService
from app.services.posts import PostNotFound, PostService, PublishBlocked

logger = logging.getLogger("manu.publishing")

# HTTPX ограничивает отдельные фазы запроса; дополнительно ограничиваем весь
# вызов (включая загрузку альбома). Сверка начинается не раньше дедлайна + запас.
PUBLISH_SEND_TIMEOUT_SECONDS = 120
PUBLISH_STALE_AFTER = timedelta(seconds=PUBLISH_SEND_TIMEOUT_SECONDS + 60)



class PublishingError(Exception):
    """Базовая ошибка публикации."""


class PublisherNotConfigured(PublishingError):
    """Нет токена/канала публикации (fail-closed)."""


class PublishFailed(PublishingError):
    """Определённый отказ Telegram (можно повторить)."""

    def __init__(self, message: str, job: PublishJob) -> None:
        super().__init__(message)
        self.job = job


class PublishNeedsReview(PublishingError):
    """Результат неизвестен — требуется ручная сверка."""

    def __init__(self, message: str, job: PublishJob) -> None:
        super().__init__(message)
        self.job = job


class PublishingService:
    """Публикация и сверка результатов."""

    def __init__(
        self,
        session: AsyncSession,
        publisher: TelegramPublisher | None,
        storage: StorageAdapter | None,
        channel_target: str | None,
    ) -> None:
        self.session = session
        self.publisher = publisher
        self.storage = storage
        self.channel_target = channel_target

    # --- Публикация -----------------------------------------------------

    async def publish(self, post_id: uuid.UUID) -> PublishJob:
        # Единый guard перед отправкой: флаг читается в момент выполнения,
        # а не только при постановке в очередь.
        if not get_settings().publishing_enabled:
            raise PublisherNotConfigured("Публикация отключена (publishing_enabled=false)")
        if self.publisher is None or not self.channel_target:
            raise PublisherNotConfigured("Публикация не настроена (токен/канал)")

        posts = PostService(self.session)
        # Сериализуем попытки одной публикации, включая повтор failed-job,
        # где уникальный индекс сам по себе не защищает от двойной отправки.
        post = await self.session.scalar(
            select(Post).where(Post.id == post_id).with_for_update()
            .execution_options(populate_existing=True)
        )
        if post is None:
            raise PostNotFound("Публикация не найдена")
        version = await posts.current_version(post_id)
        if version is None:
            raise PublishBlocked("У публикации нет версии")

        # Идемпотентность проверяется до approval: повтор уже опубликованной
        # версии возвращает существующую задачу, а неизвестный результат
        # блокирует слепой повтор.
        existing_job = await self._get_job(post_id, version.content_hash)
        if existing_job is not None:
            if existing_job.status == "published":
                return existing_job
            if existing_job.status in {"sending", "needs_review"}:
                raise PublishBlocked(
                    "Результат предыдущей отправки неизвестен — требуется "
                    "ручная сверка (слепой повтор запрещён)"
                )

        approval = await posts.assert_publishable(post_id, telegram_target=self.channel_target)
        telegram_target = approval.telegram_target
        assert telegram_target is not None  # Проверен; не читаем настройку повторно.
        media_paths = await self._resolve_media(version.media_ids)

        job = existing_job
        if job is not None:
            # failed → повтор по той же задаче (не создаём вторую)
            job.status = "sending"
            job.approval_id = approval.id
            job.telegram_target = telegram_target
            job.attempt += 1
            job.error = None
            job.started_at = datetime.now(UTC)
            job.finished_at = None
        else:
            job = PublishJob(
                post_id=post.id,
                approval_id=approval.id,
                channel_id=post.channel_id,
                telegram_target=telegram_target,
                content_hash=version.content_hash,
                idempotency_key=str(uuid.uuid4()),
                status="sending",
                attempt=1,
                started_at=datetime.now(UTC),
            )
            self.session.add(job)

        post.status = "PUBLISHING"
        try:
            await self.session.commit()
        except IntegrityError:
            # Параллельный запуск: уникальность (post_id, content_hash)
            await self.session.rollback()
            existing = await self._get_job(post_id, version.content_hash)
            if existing is not None and existing.status == "published":
                return existing
            raise PublishBlocked("Публикация уже выполняется") from None

        # Долговечный sending уже записан. Захватываем post → job повторно,
        # до сети: sweeper/resolve не могут вмешаться в живой вызов. Старый
        # процесс, возобновившийся после сверки, не имеет права отправлять.
        claimed_job_id, claimed_attempt = job.id, job.attempt
        post = await posts.get_for_update(post_id)
        job = await self._lock_job(claimed_job_id)
        if (
            job.status != "sending"
            or job.attempt != claimed_attempt
            or post.status != "PUBLISHING"
        ):
            raise PublishBlocked("Попытка отправки больше не активна — требуется сверка")

        try:
            async with asyncio.timeout(PUBLISH_SEND_TIMEOUT_SECONDS):
                result = await self.publisher.publish_post(
                    channel=telegram_target,
                    text=version.content or "",
                    entities=version.telegram_entities,
                    media_paths=media_paths,
                )
        except (AdapterTimeout, AdapterUnavailable, AdapterUncertain, TimeoutError) as exc:
            job.status = "needs_review"
            job.error = str(exc) or "Истёк общий срок отправки — результат неизвестен"
            job.finished_at = datetime.now(UTC)
            await self.session.commit()
            await self.session.refresh(job)
            logger.warning("Publish job %s needs manual review: %s", job.id, exc)
            return job
        except AdapterResponseError as exc:
            job.status = "failed"
            job.error = str(exc)
            job.finished_at = datetime.now(UTC)
            post.status = "APPROVED"
            await self.session.commit()
            await self.session.refresh(job)
            raise PublishFailed(str(exc), job) from exc
        except Exception as exc:
            job.status = "needs_review"
            job.error = str(exc)[:1000]
            job.finished_at = datetime.now(UTC)
            await self.session.commit()
            await self.session.refresh(job)
            logger.exception("Publish job %s unexpected error", job.id)
            return job

        job.status = "published"
        job.telegram_message_id = result.message_id
        job.response = result.raw
        job.finished_at = datetime.now(UTC)
        post.status = "PUBLISHED"
        await self.session.commit()
        await self.session.refresh(job)
        return job

    # --- Восстановление и ручная сверка ----------------------------------

    async def recover_stale(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> list[PublishJob]:
        """Ничего не отправляет: только переводит потерянные sending на сверку."""
        now = now or datetime.now(UTC)
        cutoff = now - PUBLISH_STALE_AFTER
        stale_time = func.coalesce(PublishJob.started_at, PublishJob.updated_at)
        # Первой блокируем ту же строку поста, что и публикация/resolve.
        # Живой сетевой вызов держит эту блокировку до коммита результата.
        candidates = await self.session.execute(
            select(PublishJob.id)
            .join(Post, Post.id == PublishJob.post_id)
            .where(PublishJob.status == "sending", stale_time <= cutoff)
            .order_by(stale_time, PublishJob.id)
            .limit(limit)
            .with_for_update(of=Post, skip_locked=True)
        )
        recovered: list[PublishJob] = []
        for job_id in candidates.scalars().all():
            job = await self._lock_job(job_id)
            if job.status != "sending" or (job.started_at or job.updated_at) > cutoff:
                continue
            job.status = "needs_review"
            job.finished_at = now
            job.error = "Обнаружена незавершённая отправка: результат неизвестен, нужна сверка"
            recovered.append(job)
            await write_audit(
                self.session,
                action="publish_recovered_needs_review",
                entity="publish_job",
                entity_id=str(job.id),
                detail={
                    "post_id": str(job.post_id),
                    "telegram_target": job.telegram_target,
                    "attempt": job.attempt,
                },
            )
            logger.warning("Publish job %s: stale sending moved to needs_review", job.id)
        await self.session.commit()
        return recovered

    async def _lock_job(self, job_id: uuid.UUID) -> PublishJob:
        job = await self.session.scalar(
            select(PublishJob)
            .where(PublishJob.id == job_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if job is None:
            raise PublishingError("Задача публикации не найдена")
        return job

    async def resolve(
        self,
        job_id: uuid.UUID,
        *,
        outcome: str,
        telegram_message_id: int | None = None,
        note: str | None = None,
    ) -> PublishJob:
        job = await self.get_job(job_id)
        post = await PostService(self.session).get_for_update(job.post_id)
        job = await self._lock_job(job_id)
        if job.status != "needs_review":
            raise PublishBlocked(f"Сверка доступна только для needs_review, а не {job.status}")
        if post.status != "PUBLISHING":
            raise PublishBlocked("Состояние публикации изменилось — требуется ручная диагностика")

        if outcome == "published":
            if type(telegram_message_id) is not int or telegram_message_id <= 0:
                raise PublishingError("Для outcome=published нужен telegram_message_id")
            job.status = "published"
            job.telegram_message_id = telegram_message_id
            job.response = {
                "manual_resolution": True,
                "note": note,
                "message_id": telegram_message_id,
            }
            job.finished_at = datetime.now(UTC)
            post.status = "PUBLISHED"
        elif outcome == "failed":
            job.status = "failed"
            job.error = note or "Ручная сверка: публикация не выполнена"
            job.finished_at = datetime.now(UTC)
            post.status = "APPROVED"
        else:
            raise PublishingError("outcome должен быть published или failed")

        await self.session.commit()
        await self.session.refresh(job)
        return job

    # --- Чтение ---------------------------------------------------------

    async def get_job(self, job_id: uuid.UUID) -> PublishJob:
        job = await self.session.scalar(select(PublishJob).where(PublishJob.id == job_id))
        if job is None:
            raise PublishingError("Задача публикации не найдена")
        return job

    async def list_jobs(
        self,
        *,
        post_id: uuid.UUID | None = None,
        status_filter: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PublishJob]:
        stmt = select(PublishJob)
        if post_id is not None:
            stmt = stmt.where(PublishJob.post_id == post_id)
        if status_filter:
            stmt = stmt.where(PublishJob.status == status_filter)
        stmt = stmt.order_by(PublishJob.created_at.desc()).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars().all())

    async def _get_job(self, post_id: uuid.UUID, content_hash: str) -> PublishJob | None:
        return await self.session.scalar(
            select(PublishJob).where(
                PublishJob.post_id == post_id,
                PublishJob.content_hash == content_hash,
            )
        )

    # --- Медиа -----------------------------------------------------------

    async def _resolve_media(self, media_ids: list | None) -> list[Path]:
        if not media_ids:
            return []
        if self.storage is None:
            raise PublishBlocked("Хранилище медиа не настроено")

        library = MediaLibraryService(self.session, self.storage)
        paths: list[Path] = []
        for raw_id in media_ids:
            try:
                media_id = uuid.UUID(str(raw_id))
            except (ValueError, AttributeError) as exc:
                raise PublishBlocked("Некорректный media_id") from exc

            asset = await self.session.scalar(select(MediaAsset).where(MediaAsset.id == media_id))
            if asset is None:
                raise PublishBlocked("Медиа не найдено в медиатеке")

            decision = await library.usage_decision(media_id)
            if not decision.allowed:
                raise PublishBlocked(f"Медиа {raw_id}: {decision.reason}")

            if not asset.local_path:
                raise PublishBlocked("Медиа не скопировано в локальное хранилище")
            path = self.storage.resolve(asset.local_path)
            if not path.is_file():
                raise PublishBlocked("Файл медиа отсутствует в хранилище")
            paths.append(path)
        return paths
