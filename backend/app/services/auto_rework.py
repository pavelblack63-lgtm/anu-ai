"""Автоматическая AI-доработка после перевода поста в REVISION.

Правило: любой запрос на доработку (кнопка в Telegram, Dashboard, API)
сразу переписывается моделью — без ручного нажатия «Доработать».
Если AI недоступен/упал — пост остаётся в REVISION, ошибка возвращается
вызывающему (он показывает её человеку), решение не подменяется молча.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError
from app.core.config import get_settings
from app.domain.models import Post, User
from app.services.ai_runtime import build_orchestrator
from app.services.posts import PostError
from app.services.revisions import RevisionReworkService

logger = logging.getLogger(__name__)


async def auto_rework_post(
    session: AsyncSession, post_id: uuid.UUID, actor: User | None
) -> tuple[Post | None, str | None]:
    """Запускает AI-доработку по открытому запросу.

    Возвращает (post | None, error | None): при успехе post уже в IN_REVIEW
    (новая версия vN+1, запрос закрыт, уведомления в outbox).
    """
    if not get_settings().auto_rework_enabled:
        return None, "auto_rework_disabled"
    orchestrator = await build_orchestrator(session)
    hermes = getattr(orchestrator, "hermes", None)
    try:
        post, _version, _meta = await RevisionReworkService(session, orchestrator).rework(
            post_id, actor
        )
        logger.info("авто-доработка поста %s: новая версия → IN_REVIEW", post_id)
        return post, None
    except (PostError, AdapterError) as exc:
        logger.warning("авто-доработка поста %s не удалась: %s", post_id, exc, exc_info=True)
        return None, str(exc)
    finally:
        if hermes is not None:
            try:
                await hermes.aclose()
            except Exception:  # pragma: no cover - закрытие клиента не критично
                logger.debug("aclose Hermes-адаптера не удался", exc_info=True)
