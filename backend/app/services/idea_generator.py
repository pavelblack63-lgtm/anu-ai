"""Генератор идей контента (§6.3) через AI-исполнитель.

Идеи строятся на истории канала и справочниках. Жёсткие ограничения:
  * никаких выдуманных фактов, статистики и ссылок;
  * если для идеи нужен внешний факт — `needs_research=True`;
  * ссылки в идее запрещены (их неоткуда взять до research).
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterResponseError, AIUnavailable
from app.agents.orchestrator import AITaskRunner
from app.domain.models import (
    AudienceSegment,
    BrandVoiceProfile,
    Channel,
    ContentIdea,
    ImportedMessage,
    Rubric,
)

_URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)


def _contains_url(value: str | None) -> bool:
    return bool(value and _URL_RE.search(value))


class IdeaGenerator:
    """Генерирует и сохраняет идеи публикаций."""

    def __init__(self, session: AsyncSession, runner: AITaskRunner | None) -> None:
        self.session = session
        self.runner = runner

    async def generate(
        self,
        channel_id: uuid.UUID,
        *,
        count: int = 5,
        segment: str | None = None,
        rubric: str | None = None,
        goal: str | None = None,
        season: str | None = None,
        timeout_seconds: int = 120,
    ) -> list[ContentIdea]:
        if self.runner is None:
            raise AIUnavailable("Нет AI-исполнителя для генерации идей")

        channel = await self.session.scalar(select(Channel).where(Channel.id == channel_id))
        if channel is None:
            raise ValueError("Канал не найден")

        rubric_rows = (
            (
                await self.session.execute(
                    select(Rubric)
                    .where(Rubric.is_active.is_(True))
                    .order_by(Rubric.priority.desc())
                )
            )
            .scalars()
            .all()
        )
        segment_rows = (
            (await self.session.execute(select(AudienceSegment).order_by(AudienceSegment.code)))
            .scalars()
            .all()
        )
        rubric_by_name = {r.name: r for r in rubric_rows}
        segment_by_code = {s.code: s for s in segment_rows}

        recent = (
            (
                await self.session.execute(
                    select(ImportedMessage)
                    .where(
                        ImportedMessage.channel_id == channel_id,
                        ImportedMessage.text.is_not(None),
                    )
                    .order_by(ImportedMessage.date.desc())
                    .limit(15)
                )
            )
            .scalars()
            .all()
        )

        profile = (
            (
                await self.session.execute(
                    select(BrandVoiceProfile)
                    .where(
                        BrandVoiceProfile.channel_id == channel_id,
                        BrandVoiceProfile.is_active.is_(True),
                    )
                    .order_by(BrandVoiceProfile.version.desc())
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )

        context = {
            "channel": {"title": channel.title, "telegram_id": channel.telegram_id},
            "rubrics": [
                {
                    "name": r.name,
                    "priority": r.priority,
                    "target_segment": (
                        None  # код сегмента не обязателен для идей
                    ),
                }
                for r in rubric_rows
            ],
            "segments": [{"code": s.code, "name": s.name} for s in segment_rows],
            "recent_posts": [
                {"id": m.telegram_message_id, "text": (m.text or "")[:400]} for m in recent
            ],
            "brand_voice": profile.overall_character if profile else None,
        }
        payload: dict[str, Any] = {
            "count": count,
            "segment": segment,
            "rubric": rubric,
            "goal": goal,
            "season": season,
        }

        result = await self.runner.run(
            "idea_generation",
            payload,
            context,
            json_output=True,
            timeout_seconds=timeout_seconds,
        )
        raw_ideas = (result.data or {}).get("ideas")
        if not isinstance(raw_ideas, list):
            raise AdapterResponseError("Модель не вернула список идей")

        created: list[ContentIdea] = []
        for raw in raw_ideas[: max(count, 0)]:
            idea = self._build_idea(
                raw,
                channel_id=channel_id,
                rubric_by_name=rubric_by_name,
                segment_by_code=segment_by_code,
            )
            if idea is not None:
                self.session.add(idea)
                created.append(idea)

        if not created:
            raise AdapterResponseError("Модель не вернула ни одной корректной идеи")

        await self.session.flush()
        return created

    # --- Валидация одной идеи ------------------------------------------

    @staticmethod
    def _build_idea(
        raw: Any,
        *,
        channel_id: uuid.UUID,
        rubric_by_name: dict[str, Rubric],
        segment_by_code: dict[str, AudienceSegment],
    ) -> ContentIdea | None:
        if not isinstance(raw, dict):
            return None

        title = str(raw.get("title") or "").strip()
        description = str(raw.get("description") or "").strip()
        if not title or not description:
            return None

        information_cause = raw.get("information_cause")
        potential_cta = raw.get("potential_cta")
        information_cause = str(information_cause).strip() if information_cause else None
        potential_cta = str(potential_cta).strip() if potential_cta else None

        # Защита от выдуманных источников: ссылок в идее быть не должно
        if any(_contains_url(v) for v in (description, information_cause, potential_cta)):
            return None

        rubric_name = raw.get("rubric")
        segment_code = raw.get("segment")
        rubric = rubric_by_name.get(rubric_name) if isinstance(rubric_name, str) else None
        segment = segment_by_code.get(segment_code) if isinstance(segment_code, str) else None

        try:
            priority = int(raw.get("priority", 0))
        except (TypeError, ValueError):
            priority = 0

        return ContentIdea(
            channel_id=channel_id,
            title=title[:255],
            description=description,
            goal=str(raw["goal"]).strip() if raw.get("goal") else None,
            format=str(raw["format"]).strip()[:64] if raw.get("format") else None,
            information_cause=information_cause,
            potential_cta=potential_cta,
            needs_research=bool(raw.get("needs_research", False)),
            needs_image=bool(raw.get("needs_image", False)),
            priority=priority,
            status="proposed",
            segment_id=segment.id if segment else None,
            rubric_id=rubric.id if rubric else None,
        )
