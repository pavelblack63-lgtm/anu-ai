"""Импорт Telegram-архива."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session
from app.schemas.telegram import ImportBatchOut, ImportReport
from app.services import telegram_import as svc

router = APIRouter(prefix="/import", tags=["import"])


@router.post("", response_model=ImportBatchOut, summary="Импорт архива")
async def run_import(
    path: str | None = None,
    media_root: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> ImportBatchOut:
    """Импортирует `result.json` в PostgreSQL.

    По умолчанию — `data/import/source/result.json` (§22, шаг 7).
    `media_root` — каталог с медиафайлами для проверки наличия
    (по умолчанию — каталог рядом с result.json).
    Идемпотентно: повторный запуск не создаёт дубликатов.
    """
    settings = get_settings()
    default_src = Path(__file__).resolve().parents[4] / "data" / "import" / "source" / "result.json"
    src = path or settings.import_source_path or str(default_src)

    # Ограничение размера файла (§14 — валидация загрузок)
    src_path = Path(src)
    if src_path.exists() and src_path.stat().st_size > settings.import_max_file_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Файл больше {settings.import_max_file_bytes} байт",
        )

    try:
        batch = await svc.import_export(session, src, media_root=media_root)
    except svc.TelegramImportError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return ImportBatchOut.model_validate(batch)


@router.get("/batches", response_model=list[ImportBatchOut], summary="Запуски импорта")
async def list_import_batches(
    limit: int = 20,
    offset: int = 0,
    session: AsyncSession = Depends(get_session),
) -> list[ImportBatchOut]:
    """История запусков импорта (новые сверху)."""
    batches = await svc.list_batches(session, limit=limit, offset=offset)
    return [ImportBatchOut.model_validate(b) for b in batches]


@router.get("/batches/{batch_id}", response_model=ImportBatchOut, summary="Запуск импорта")
async def get_import_batch(
    batch_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> ImportBatchOut:
    """Один запуск импорта с отчётом."""
    batch = await svc.get_batch(session, batch_id)
    if batch is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Запуск импорта не найден"
        )
    return ImportBatchOut.model_validate(batch)


@router.get(
    "/batches/{batch_id}/report",
    response_model=ImportReport,
    summary="Отчёт импорта",
)
async def get_import_report(
    batch_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> ImportReport:
    """Полный отчёт импорта (§6, Этап 3)."""
    batch = await svc.get_batch(session, batch_id)
    if batch is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Запуск импорта не найден"
        )
    if batch.report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Отчёт отсутствует (импорт не завершён)",
        )
    return ImportReport.model_validate(batch.report)
