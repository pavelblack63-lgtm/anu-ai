"""Генерация постов из шаблонов и постановка в пайплайн согласования/публикации."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Channel
from app.services.posts import PostService


@dataclass
class HourlyTemplate:
    """Шаблон часового поста."""

    id: str
    title_template: str
    content_template: str
    segment: str
    schedule_offset_minutes: int
    variables: dict[str, list[str] | str]

    @classmethod
    def from_file(cls, path: Path) -> HourlyTemplate:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            id=data["id"],
            title_template=data["title_template"],
            content_template=data["content_template"],
            segment=data["segment"],
            schedule_offset_minutes=data.get("schedule_offset_minutes", 30),
            variables=data.get("variables", {}),
        )

    def render(self, now: datetime) -> tuple[str, str]:
        """Рендерит заголовок и контент с подстановкой переменных."""
        vars_map = {
            "date": now.strftime("%d.%m.%Y"),
            "time": now.strftime("%H:%M"),
            "datetime": now.strftime("%d.%m.%Y %H:%M"),
        }
        # Случайные значения из массивов
        for key, value in self.variables.items():
            if isinstance(value, list) and value:
                vars_map[key] = random.choice(value)
            elif isinstance(value, str):
                vars_map[key] = value

        title = self.title_template.format(**vars_map)
        content = self.content_template.format(**vars_map)
        return title, content


class HourlyPostGenerator:
    """Создаёт посты из шаблонов и ставит их в пайплайн."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.post_service = PostService(session)

    async def generate_and_schedule(self) -> dict[str, Any]:
        """Генерирует посты из всех активных шаблонов и ставит в очередь."""
        templates = self._load_templates()
        now = datetime.now(UTC)

        report: dict[str, Any] = {
            "templates_processed": len(templates),
            "posts_created": 0,
            "posts_scheduled": 0,
            "errors": {},
        }

        for template in templates:
            try:
                title, content = template.render(now)

                # Находим канал для этого сегмента
                channel = await self._get_channel_for_segment(template.segment)
                if not channel:
                    report["errors"][template.id] = (
                        f"Канал для сегмента {template.segment} не найден"
                    )
                    continue

                # Создаём черновик
                post, _version = await self.post_service.create(
                    channel_id=channel.id,
                    title=title,
                    content=content,
                    segment_id=await self._get_segment_id(template.segment),
                )

                # Отправляем на согласование
                await self.post_service.submit(post.id)

                # Ставим на расписание
                scheduled_at = now + timedelta(minutes=template.schedule_offset_minutes)
                await self.post_service.set_schedule(post.id, scheduled_at)

                report["posts_created"] += 1
                report["posts_scheduled"] += 1

            except Exception as exc:
                report["errors"][template.id] = f"{type(exc).__name__}: {exc}"

        return report

    def _load_templates(self) -> list:
        """Загружает все JSON-шаблоны из папки templates/hourly_posts/."""
        templates_dir = Path(__file__).resolve().parents[1] / "templates" / "hourly_posts"
        templates = []
        for path in templates_dir.glob("*.json"):
            try:
                templates.append(HourlyTemplate.from_file(path))
            except Exception as exc:
                # Логируем, но не роняем весь процесс
                print(f"Failed to load template {path}: {exc}")
        return templates

    async def _get_channel_for_segment(self, segment_code: str) -> Channel | None:
        """Находит канал для сегмента (пока берём первый активный)."""
        result = await self.session.execute(
            select(Channel).where(Channel.channel_type == "channel").limit(1)
        )
        return result.scalars().first()

    async def _get_segment_id(self, segment_code: str) -> str | None:
        """Находит ID сегмента по коду."""
        from app.domain.models import AudienceSegment

        result = await self.session.execute(
            select(AudienceSegment.id).where(AudienceSegment.code == segment_code)
        )
        row = result.first()
        return str(row[0]) if row else None

