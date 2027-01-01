"""Доработка публикаций: AI-переписывание версии по замечаниям ревьюера.

Цикл доработки:
    IN_REVIEW --«На доработку»--> REVISION (открытый PostRevision + комментарий)
    REVISION --AI rework--> новая версия vN+1 --> submit --> IN_REVIEW.

Сервис не одобряет и не публикует: он лишь создаёт новую версию и возвращает
публикацию на согласование. Approval по-прежнему выдаёт только OWNER
(железное правило 1), а решение о публикации принимает PublishingService.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterResponseError, AIUnavailable
from app.agents.orchestrator import AITaskRunner
from app.domain.models import Channel, MediaAsset, Post, PostVersion, User
from app.services.ai_runtime import build_image_generation_provider
from app.services.auth import write_audit
from app.services.media_library import MediaLibraryService
from app.services.media_storage import build_media_storage
from app.services.posts import REVISION, PostService, PostStateError

logger = logging.getLogger(__name__)

# Задача с ролью post_writer; выполняется редакционным исполнителем.
REWORK_TASK_TYPE = "text_generation"
IMAGE_WIDTH = 1024
IMAGE_HEIGHT = 1536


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


class RevisionReworkService:
    """AI-доработка публикации в статусе REVISION."""

    def __init__(self, session: AsyncSession, runner: AITaskRunner | None) -> None:
        self.session = session
        self.runner = runner
        self.posts = PostService(session)

    async def _generate_image(self, post: Post, image_prompt: str) -> MediaAsset:
        """Новое фото по описанию модели → медиатека с правами owned."""
        provider = await build_image_generation_provider(self.session)
        if provider is None:
            raise AIUnavailable(
                "Провайдер генерации изображений не настроен — фото по замечанию не заменить"
            )
        storage = build_media_storage()
        try:
            generated = await provider.generate(
                image_prompt, width=IMAGE_WIDTH, height=IMAGE_HEIGHT
            )
            stored = await storage.save_bytes(
                generated.image_bytes,
                filename="generated",
                mime_type=generated.mime_type,
            )
        finally:
            try:
                await provider.aclose()
            except Exception:  # pragma: no cover - закрытие клиента не критично
                logger.debug("aclose image provider не удался", exc_info=True)
        library = MediaLibraryService(self.session, storage)
        asset = await library.register_generated(
            channel_id=post.channel_id,
            provider=generated.provider,
            prompt=image_prompt,
            stored=stored,
            width=generated.width or IMAGE_WIDTH,
            height=generated.height or IMAGE_HEIGHT,
        )
        await library.set_rights(asset.id, rights_status="owned")
        return asset

    async def rework(
        self, post_id: uuid.UUID, actor: User | None = None
    ) -> tuple[Post, PostVersion, dict[str, Any]]:
        post = await self.posts.get(post_id)
        if post.status != REVISION:
            raise PostStateError(f"Доработать с AI можно только из REVISION, а не {post.status}")
        revision = await self.posts.open_revision(post_id)
        if revision is None:
            raise PostStateError("Нет открытого запроса на доработку")
        version = await self.posts.current_version(post_id)
        if version is None:
            raise PostStateError("У публикации нет версии")
        if self.runner is None:
            raise AIUnavailable(
                "AI-провайдер не настроен: добавьте провайдера в Настройках → Провайдеры"
            )

        channel = await self.session.scalar(select(Channel).where(Channel.id == post.channel_id))
        signature = (channel.signature or "").strip() if channel else ""
        current_content = (version.content or "").strip()
        # Подпись канала — служебная: модель её не переписывает и не видит,
        # платформа добавит её к новой версии сама (apply_signature).
        if signature and current_content.endswith(signature):
            current_content = current_content[: -len(signature)].rstrip()
        media_prompts: list[str] = []
        if version.media_ids:
            assets = (
                await self.session.scalars(
                    select(MediaAsset).where(MediaAsset.id.in_(version.media_ids))
                )
            ).all()
            media_prompts = [a.prompt for a in assets if a.prompt]
        payload: dict[str, Any] = {
            "task": "rework",
            "feedback": revision.comment or "",
            "current_title": version.title,
            "current_content": current_content,
            "current_media_prompts": media_prompts,
            "has_media": bool(version.media_ids),
            "revision_round": post.revision_round,
            "expected_output": {
                "title": "string",
                "content": "string",
                "media_action": "keep | replace | remove",
                "image_prompt": "string | null",
            },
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
                "Замечание может касаться ФОТО, а не только текста: "
                "«другое фото», «без человека», «убери фото с человеком», «добавь/убери фото» — "
                "тогда media_action='replace' и в image_prompt дай детальное описание НОВОГО "
                "изображения по теме поста (вертикаль 1024x1536): сцена, предметы/фигура, свет, "
                "ракурс, стиль канала; требования feedback выполняй буквально — при «без человека» "
                "не упоминай людей, руки, силуэты и отражения с людьми, опиши предметную сцену; "
                "при «убрать фото совсем» — media_action='remove', "
                "image_prompt=null. "
                "Если замечание только про текст — media_action='keep', image_prompt=null. "
                'Верни JSON: {"title": ..., "content": ..., '
                '"media_action": ..., "image_prompt": ...}.'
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

        media_action = str(data.get("media_action") or "").strip().lower()
        image_prompt = str(data.get("image_prompt") or "").strip()
        if media_action not in {"keep", "replace", "remove"}:
            media_action = "replace" if image_prompt else "keep"
        new_media_ids: list[Any] | None = None
        media_id: str | None = None
        if media_action == "remove":
            new_media_ids = []
        elif media_action == "replace":
            if not image_prompt:
                raise AdapterResponseError("Модель не вернула image_prompt для замены фото")
            asset = await self._generate_image(post, image_prompt)
            new_media_ids = [str(asset.id)]
            media_id = str(asset.id)

        new_post, new_version = await self.posts.update_content(
            post_id,
            title=title[:255],
            content=content,
            telegram_entities=[],
            editor_doc=_plain_doc(content),
            media_ids=new_media_ids,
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
                "media_action": media_action,
                "media_id": media_id,
            },
        )
        logger.info(
            "post %s reworked by AI: v%s (%s)", post_id, new_version.version_number, result.source
        )
        return (
            new_post,
            new_version,
            {
                "source": result.source,
                "role": result.role,
                "usage": result.usage,
                "media_action": media_action,
                "media_id": media_id,
            },
        )
