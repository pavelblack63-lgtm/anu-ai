from __future__ import annotations

"""REST API для управления часовой генерацией постов."""
from datetime import timedelta


import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_session, require_owner
from app.db.session import dispose_engine, get_session_factory
from app.domain.models import User
from app.workers.celery_app import celery_app

router = APIRouter(prefix="/hourly-posts", tags=["hourly-posts"])


@router.get("/status", summary="Статус часовой генерации")
async def hourly_status() -> dict[str, Any]:
    """Возвращает статус расписания и доступные шаблоны."""
    # Проверяем beat schedule через celery
    inspect = celery_app.control.inspect()
    scheduled = inspect.scheduled() or {}
    active = inspect.active() or {}

    templates_dir = Path(__file__).resolve().parents[2] / "templates" / "hourly_posts"
    templates = []
    for path in templates_dir.glob("*.json"):
        try:
            import json
            data = json.loads(path.read_text(encoding="utf-8"))
            templates.append({
                "id": data.get("id"),
                "segment": data.get("segment"),
                "schedule_offset_minutes": data.get("schedule_offset_minutes", 30),
            })
        except Exception:
            pass

    return {
        "beat_schedule": scheduled,
        "active_tasks": active,
        "templates": templates,
        "templates_count": len(templates),
    }


@router.post("/trigger", summary="Запустить генерацию вручную (OWNER)")
async def trigger_hourly_generation(
    _: User = Depends(require_owner),
) -> dict[str, Any]:
    """Ручной запуск задачи генерации постов (требует права OWNER)."""
    # Отправляем задачу в Celery
    result = celery_app.send_task("app.workers.hourly_tasks.generate_hourly_posts")
    return {
        "task_id": result.id,
        "status": "sent",
        "message": "Задача генерации отправлена в очередь. Проверьте статус через /status или логи worker.",
    }


@router.get("/templates", summary="Список шаблонов")
async def list_templates() -> list[dict[str, Any]]:
    """Возвращает список доступных шаблонов с их конфигурацией."""
    templates_dir = Path(__file__).resolve().parents[3] / "templates" / "hourly_posts"
    templates = []
    for path in templates_dir.glob("*.json"):
        try:
            import json
            data = json.loads(path.read_text(encoding="utf-8"))
            templates.append(data)
        except Exception:
            pass
    return templates


@router.post("/templates/{template_id}/test", summary="Тестовый рендер шаблона (OWNER)")
async def test_template(
    template_id: str,
    _: User = Depends(require_owner),
) -> dict[str, Any]:
    """Тестово рендерит шаблон без сохранения в БД."""
    templates_dir = Path(__file__).resolve().parents[3] / "templates" / "hourly_posts"
    path = templates_dir / f"{template_id}.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Шаблон не найден")

    import json
    from datetime import UTC, datetime
    from app.services.hourly_post_generator import HourlyTemplate

    template = HourlyTemplate.from_file(path)
    now = datetime.now(UTC)
    title, content = template.render(now)

    return {
        "template_id": template_id,
        "rendered_title": title,
        "rendered_content": content,
        "scheduled_at": (now + timedelta(minutes=template.schedule_offset_minutes)).isoformat(),
    }

