"""Доработка публикаций: AI-переписывание версии по замечаниям ревьюера.

Цикл доработки:
    IN_REVIEW --«На доработку»--> REVISION (открытый PostRevision + комментарий)
    REVISION --AI rework--> новая версия vN+1 --> submit --> IN_REVIEW.

Сервис не одобряет и не публикует: он лишь создаёт новую версию и возвращает
публикацию на согласование. Approval по-прежнему выдаёт только OWNER
(железное правило 1), а решение о публикации принимает PublishingService.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterResponseError, AIUnavailable
from app.agents.orchestrator import AITaskRunner
from app.domain.models import Channel, Post, PostVersion, User
from app.services.auth import write_audit
from app.services.posts import REVISION, PostService, PostStateError

logger = logging.getLogger(__name__)

# Задача с ролью post_writer; разрешена без Hermes (ADR-006).
REWORK_TASK_TYPE = "text_generation"


def _plain_doc(text: str) -> dict[str, Any]:
    """Минимальный TipTap-документ из простого текста (чтобы editor_doc не отставал)."""
    paragraphs = [part for part in (text or "").split("\n\n") if part.strip()]
    return {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": paragraph}],
            }
            for paragraph in paragraphs
        ]
        or [{"type": "paragraph"}],
    }


class ReworkInProgress(PostStateError):
    """Another snapshot of the same post is currently being generated."""


class RevisionReworkService:
    """AI-доработка публикации в статусе REVISION."""

    def __init__(self, session: AsyncSession, runner: AITaskRunner | None) -> None:
        self.session = session
        self.runner = runner
        self.posts = PostService(session)

    async def rework(
        self, post_id: uuid.UUID, actor: User | None = None, *,
        expected_revision_id: uuid.UUID | None = None,
        expected_version_id: uuid.UUID | None = None,
        expected_comment: str | None = None,
    ) -> tuple[Post, PostVersion, dict[str, Any]]:
        # Do not hold the post row lock during a model call. An advisory claim
        # prevents two workers from generating for the same post simultaneously.
        bind = self.session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            key = int.from_bytes(
                hashlib.blake2b(post_id.bytes, digest_size=8, person=b"manu-rework").digest(),
                signed=True,
            )
            claimed = await self.session.scalar(
                text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key}
            )
            if not claimed:
                raise ReworkInProgress("AI-доработка этой публикации уже выполняется")

        post = await self.posts.get(post_id)
        if post.status != REVISION:
            raise PostStateError(f"Доработать с AI можно только из REVISION, а не {post.status}")
        revision = await self.posts.open_revision(post_id)
        if revision is None:
            raise PostStateError("Нет открытого запроса на доработку")
        version = await self.posts.current_version(post_id)
        if version is None:
            raise PostStateError("У публикации нет версии")
        if expected_revision_id is not None and (
            revision.id != expected_revision_id
            or version.id != expected_version_id
            or revision.comment != expected_comment
        ):
            raise PostStateError("Пост или запрос изменились — устаревшая задача AI не выполнена")
        if self.runner is None:
            raise AIUnavailable(
                "AI-провайдер не настроен: добавьте провайдера в Настройках → Провайдеры"
            )

        # Store values, not mutable ORM objects, before awaiting the model.
        original_version_id = version.id
        original_revision_id = revision.id
        original_comment = revision.comment
        original_round = post.revision_round
        channel = await self.session.scalar(select(Channel).where(Channel.id == post.channel_id))
        signature = (channel.signature or "").strip() if channel else ""
        current_content = (version.content or "").strip()
        # Подпись канала — служебная: модель её не переписывает и не видит,
        # платформа добавит её к новой версии сама (apply_signature).
        if signature and current_content.endswith(signature):
            current_content = current_content[: -len(signature)].rstrip()
        payload: dict[str, Any] = {
            "task": "rework",
            "feedback": revision.comment or "",
            "current_title": version.title,
            "current_content": current_content,
            "revision_round": post.revision_round,
            "expected_output": {"title": "string", "content": "string"},
        }
        context: dict[str, Any] = {
            "channel": {
                "title": channel.title if channel else None,
                "username": channel.username if channel else None,
            },
            "signature": channel.signature if channel else None,
            "instructions": (
                "Перепиши пост по замечаниям ревьюера. Сохрани тему и голос канала. "
                "ОБЯЗАТЕЛЬНО переформатируй текст в более читабельный вид: "
                "короткие абзацы (1–3 строки), пустая строка между смысловыми блоками, "
                "один абзац — одна мысль, "
                "длинные предложения разбей, перечисление из 3+ пунктов — "
                "списком «—» или «1. 2. 3.». "
                "Выполни требования из feedback буквально, включая ограничения: "
                "«сократи на треть» — итог примерно на треть короче исходного; "
                "«заголовок не меняй» — верни заголовок без изменений; "
                "«добавь вопрос» — вопрос должен быть в конце текста. "
                "Не выдумывай факты, цифры, имена и истории клиентов: если нужен пример, "
                "опирайся на то, что уже есть в тексте, или сформулируй его обобщённо. "
                "Подпись канала не добавляй — платформа добавит её сама. "
                'Верни JSON: {"title": ..., "content": ...}.'
            ),
        }

        result = await self.runner.run(
            REWORK_TASK_TYPE,
            payload,
            context,
            json_output=True,
        )
        data = result.data or {}
        title = str(data.get("title") or "").strip() or version.title
        content = str(data.get("content") or "").strip()
        if not content:
            raise AdapterResponseError("Модель не вернула content для доработки")

        # A human may have edited, cancelled or re-submitted while the model
        # was running. Verify the exact snapshot under the common state lock.
        fresh_post = await self.posts.get_for_update(post_id)
        fresh_version = await self.posts.current_version(post_id)
        fresh_revision = await self.posts.open_revision(post_id)
        if (
            fresh_post.status != REVISION
            or fresh_post.revision_round != original_round
            or fresh_version is None
            or fresh_version.id != original_version_id
            or fresh_revision is None
            or fresh_revision.id != original_revision_id
            or fresh_revision.comment != original_comment
        ):
            raise PostStateError("Пост или запрос изменились — устаревший результат AI не применён")

        new_post, new_version = await self.posts.update_content(
            post_id,
            title=title[:255],
            content=content,
            telegram_entities=[],
            editor_doc=_plain_doc(content),
            created_by_id=actor.id if actor else None,
        )
        # update_content оставляет REVISION → submit закрывает запрос и уведомляет ревьюеров
        await self.posts.submit(post_id)
        await write_audit(
            self.session,
            action="post_reworked_ai",
            user_id=actor.id if actor else None,
            entity="post",
            entity_id=str(post_id),
            detail={
                "version": new_version.version_number,
                "revision_id": str(revision.id),
                "source": result.source,
            },
        )
        logger.info(
            "post %s reworked by AI: v%s (%s)", post_id, new_version.version_number, result.source
        )
        return (
            new_post,
            new_version,
            {"source": result.source, "role": result.role, "usage": result.usage},
        )
