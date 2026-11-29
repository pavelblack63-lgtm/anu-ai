"""Импорт Telegram-архива в PostgreSQL.

Этап 3 (первый вертикальный срез): Импорт Telegram JSON → сохранение
сообщений в PostgreSQL → просмотр истории → отчёт импорта.

Требования:
  - идемпотентность: повторный импорт не создаёт дубликатов
    (UNIQUE(channel_id, telegram_message_id) + ON CONFLICT DO NOTHING);
  - дедупликация;
  - отчёт только на фактических данных архива (§5.5 — никакой
    классификации по ключевым словам, выданной за статистику);
  - исходные данные не изменяются (§19.15).

Особенности реального экспорта (см. app/schemas/telegram.py):
  * `text` — строка или смешанный список строк/сегментов;
  * `reactions` — список, а не словарь;
  * `views`/`forwards` в экспорте отсутствуют.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Channel, ImportBatch, ImportedMessage, MediaAsset
from app.schemas.telegram import ImportReport, TelegramExport, TelegramMessage


class TelegramImportError(Exception):
    """Ошибка импорта архива.

    Названа явно, чтобы не перекрывать встроенный `ImportError`.
    """


# Размер чанка bulk-вставки. Ограничение asyncpg — 32767 параметров на
# запрос; сообщение несёт ~17 полей, поэтому 500 строк (~8.5k параметров)
# дают запас по памяти и укладываются в лимит с большим запасом.
INSERT_CHUNK_ROWS = 500


# =====================================================================
# Парсинг
# =====================================================================


def flatten_text(
    text: str | list[str | dict[str, Any]] | None,
    entities: list[dict[str, Any]] | None = None,
) -> str | None:
    """Приводит поле `text` к обычной строке.

    В Telegram export `text` бывает строкой либо смешанным списком, где
    чередуются строки и сегменты-сущности. Если `text` отсутствует,
    используется каноничный `text_entities`.

    Сегменты сохраняются в `raw` без потерь — здесь извлекается читаемый текст.
    """
    if isinstance(text, str):
        return text

    if isinstance(text, list):
        parts: list[str] = []
        for seg in text:
            if isinstance(seg, str):
                parts.append(seg)
            elif isinstance(seg, dict):
                parts.append(str(seg.get("text", "")))
        return "".join(parts)

    if entities is not None:
        parts = [str(seg.get("text", "")) for seg in entities if isinstance(seg, dict)]
        if parts:
            return "".join(parts)

    return None


# Telegram Desktop подставляет эту строку вместо пути, если файл не экспортирован.
NOT_EXPORTED_PLACEHOLDER = "(File not included. Change data exporting settings to download.)"


def _clean_path(value: str | None) -> str | None:
    """Нормализует путь к файлу из экспорта.

    Заглушку «файл не включён в выгрузку» превращает в None: пути нет,
    а сам факт «файла нет в экспорте» фиксируется статусом not_exported.
    """
    if not value:
        return None
    stripped = value.strip()
    if not stripped or stripped == NOT_EXPORTED_PLACEHOLDER:
        return None
    return stripped


def detect_media_kind(msg: TelegramMessage) -> tuple[str, str | None] | None:
    """Определяет тип медиа и путь к файлу в экспорте.

    Возвращает (kind, source_path) или None, если вложений нет.

    Приоритет: `photo` → `file` (с учётом `media_type`).
    `thumbnail` вложением не считается — это миниатюра, а не содержимое.
    Путь очищается от заглушки «файл не экспортирован» → None.
    """
    if msg.photo:
        return "photo", _clean_path(msg.photo)
    if msg.file:
        return msg.media_type or "document", _clean_path(msg.file)
    if msg.media_type:
        # медиа указано, но путь к файлу не экспортирован
        return msg.media_type, None
    return None


def compute_sha256(path: Path) -> str:
    """SHA-256 файла источника."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_export(path: Path) -> TelegramExport:
    """Загружает и валидирует `result.json`."""
    if not path.exists():
        raise TelegramImportError(f"Файл не найден: {path}")
    if not path.is_file():
        raise TelegramImportError(f"Не файл: {path}")

    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise TelegramImportError(f"Некорректный JSON: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise TelegramImportError(f"Некодировка UTF-8: {exc}") from exc

    try:
        return TelegramExport.model_validate(data)
    except Exception as exc:  # pydantic ValidationError
        raise TelegramImportError(f"Некорректная структура архива: {exc}") from exc


def _parse_dt(value: str | None) -> datetime | None:
    """ISO-дата → aware UTC datetime (или None)."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


# =====================================================================
# Импорт
# =====================================================================


async def _upsert_channel(session: AsyncSession, export: TelegramExport) -> Channel:
    """Создаёт или обновляет канал по telegram_id."""
    existing = await session.scalar(select(Channel).where(Channel.telegram_id == export.id))
    if existing is None:
        existing = Channel(
            telegram_id=export.id,
            username=None,
            title=export.name,
            channel_type=export.type,
        )
        session.add(existing)
        await session.flush()
        return existing

    changed = False
    if existing.title != export.name:
        existing.title = export.name
        changed = True
    if existing.channel_type != export.type:
        existing.channel_type = export.type
        changed = True
    if changed:
        await session.flush()
    return existing


def _build_message_rows(
    channel_id: uuid.UUID,
    batch_id: uuid.UUID,
    export: TelegramExport,
    errors: list[str],
) -> list[dict[str, Any]]:
    """Готовит строки для bulk-вставки сообщений."""
    now = datetime.now(UTC)
    rows: list[dict[str, Any]] = []

    for msg in export.messages:
        date = _parse_dt(msg.date)
        if date is None:
            errors.append(f"message id={msg.id}: некорректная дата {msg.date!r}")
            continue

        media = detect_media_kind(msg)

        rows.append(
            {
                "id": uuid.uuid4(),
                "channel_id": channel_id,
                "import_batch_id": batch_id,
                "telegram_message_id": msg.id,
                "date": date,
                "message_type": msg.type,
                "text": flatten_text(msg.text, msg.text_entities),
                "raw": msg.model_dump(by_alias=True, exclude_none=True),
                "has_media": media is not None,
                "media_count": 1 if media else 0,
                "reply_to_message_id": msg.reply_to_message_id,
                "edited_at": _parse_dt(msg.edited),
                # views/forwards отсутствуют в экспорте → остаются NULL
                "views": None,
                "forwards": None,
                "reactions": msg.reactions,
                "imported_at": now,
            }
        )
    return rows


async def _insert_messages(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Bulk-insert с идемпотентностью. Возвращает количество реально вставленных.

    Вставляется чанками: asyncpg ограничивает 32767 параметров на запрос,
    а 2537 сообщений × ~17 полей ≈ 43k параметров.
    """
    if not rows:
        return 0

    inserted = 0
    for chunk in _chunks(rows, INSERT_CHUNK_ROWS):
        stmt = (
            pg_insert(ImportedMessage)
            .values(chunk)
            .on_conflict_do_nothing(index_elements=["channel_id", "telegram_message_id"])
            .returning(ImportedMessage.id)
        )
        result = await session.execute(stmt)
        inserted += len(result.all())
    return inserted


def _chunks(items: list[Any], size: int) -> list[list[Any]]:
    """Режет список на чанки не больше `size`."""
    return [items[i : i + size] for i in range(0, len(items), size)]


async def _import_media(
    session: AsyncSession,
    channel_id: uuid.UUID,
    export: TelegramExport,
    media_root: Path,
) -> dict[str, Any]:
    """Импортирует ссылки на медиа и собирает фактическую статистику.

    Файлы НЕ копируются — только фиксируется факт наличия (§5: если
    фотографии отсутствуют, зафиксировать и запросить полный архив).

    Одна строка = одна ссылка на медиа в сообщении. `identity` =
    `<telegram_message_id>:<kind>:<source_path или ->` — гарантирует
    идемпотентность повторного импорта и то, что строк в БД ровно
    столько, сколько ссылок в отчёте (2113 для текущего архива).
    Дедупликация по пути НЕ делается: один и тот же файл, на который
    ссылаются разные сообщения, — это разные ссылки.
    """
    # telegram_message_id -> imported_message.id (для связи)
    msg_ids = await session.execute(
        select(ImportedMessage.telegram_message_id, ImportedMessage.id).where(
            ImportedMessage.channel_id == channel_id
        )
    )
    msg_id_map: dict[int, uuid.UUID] = dict(msg_ids.all())

    file_rows: list[dict[str, Any]] = []
    by_kind: Counter[str] = Counter()
    present = 0
    missing = 0
    not_exported = 0
    now = datetime.now(UTC)

    for msg in export.messages:
        media = detect_media_kind(msg)
        if media is None:
            continue
        kind, source_path = media

        # Идентичность ссылки (см. докстринг)
        identity = f"{msg.id}:{kind}:{source_path or '-'}"
        by_kind[kind] += 1

        if source_path is None:
            status = "not_exported"
            not_exported += 1
        elif (media_root / source_path).exists():
            status = "present"
            present += 1
        else:
            status = "missing"
            missing += 1

        file_rows.append(
            {
                "id": uuid.uuid4(),
                "channel_id": channel_id,
                "message_id": msg_id_map.get(msg.id),
                "identity": identity,
                "telegram_message_id": msg.id,
                "kind": kind,
                "source_path": source_path,
                "file_name": Path(source_path).name if source_path else None,
                "status": status,
                "created_at": now,
                "updated_at": now,
            }
        )

    # Идемпотентность: повторный импорт не создаёт дубликатов
    if file_rows:
        for chunk in _chunks(file_rows, INSERT_CHUNK_ROWS):
            await session.execute(
                pg_insert(MediaAsset)
                .values(chunk)
                .on_conflict_do_nothing(index_elements=["channel_id", "identity"])
            )

    # Фактические предупреждения — только на основе данных архива (§5.5)
    warnings: list[str] = []
    non_photo = {k: v for k, v in by_kind.items() if k != "photo"}
    if non_photo:
        warnings.append(
            "Не-фото вложения в экспорте: "
            + ", ".join(f"{k}={v}" for k, v in sorted(non_photo.items()))
            + ". У всех из них поле file содержит заглушку «файл не включён в "
            "выгрузку» — сами файлы отсутствуют. Для полноценного визуального "
            "анализа требуется полный архив (docs/00-AUDIT.md §4.3)."
        )
    if not_exported:
        warnings.append(
            f"У {not_exported} ссылок на медиа файл не экспортирован (status=not_exported)."
        )
    if missing:
        warnings.append(
            f"Ссылки на {missing} медиафайл(ов) есть в JSON, но в каталоге "
            f"{media_root} они не найдены."
        )

    return {
        "media_total": sum(by_kind.values()),
        "media_by_kind": dict(by_kind),
        "media_present": present,
        "media_missing": missing + not_exported,
        "media_not_exported": not_exported,
        "warnings": warnings,
    }


# =====================================================================
# Публичный API сервиса
# =====================================================================


async def import_export(
    session: AsyncSession,
    path: str | Path,
    *,
    media_root: str | Path | None = None,
    commit: bool = True,
) -> ImportBatch:
    """Импортирует `result.json` в PostgreSQL.

    Идемпотентно: повторный вызов с тем же файлом не создаёт дубликатов.

    `media_root` — каталог, в котором проверяется наличие медиафайлов.
    По умолчанию — каталог, лежащий рядом с `result.json`. Если фото не
    скопированы в проект (решение владельца: «пока без фото»), передайте
    путь к оригинальному экспорту, чтобы отчёт отражал реальность.

    Транзакционная схема:
      1) канал + батч (status=running) коммитятся сразу — чтобы запись
         о запуске существовала даже при сбое;
      2) сообщения и медиа вставляются во второй транзакции;
      3) при сбое вторая транзакция откатывается, батч помечается failed.
    """
    src = Path(path).resolve()
    if not src.exists():
        raise TelegramImportError(f"Файл не найден: {src}")

    sha256 = compute_sha256(src)
    size = src.stat().st_size
    media_dir = Path(media_root).resolve() if media_root else src.parent

    export = load_export(src)

    # --- Шаг 1: канал и батч ---
    channel = await _upsert_channel(session, export)
    batch = ImportBatch(
        channel_id=channel.id,
        source_path=str(src),
        source_sha256=sha256,
        source_size_bytes=size,
        status="running",
        started_at=datetime.now(UTC),
    )
    session.add(batch)
    await session.commit()
    await session.refresh(batch)

    # --- Шаг 2: сообщения и медиа ---
    errors: list[str] = []
    try:
        rows = _build_message_rows(channel.id, batch.id, export, errors)
        imported = await _insert_messages(session, rows)

        media = await _import_media(session, channel.id, export, media_dir)

        # Счётчики по типам и годам — фактические
        by_type: Counter[str] = Counter(m.type for m in export.messages)
        records_by_year: Counter[str] = Counter()
        for m in export.messages:
            year = _parse_dt(m.date)
            if year is not None:
                records_by_year[year.strftime("%Y")] += 1

        skipped = len(export.messages) - imported - len(errors)

        report = ImportReport(
            source_path=str(src),
            source_sha256=sha256,
            source_size_bytes=size,
            channel_telegram_id=export.id,
            channel_username=None,
            channel_title=export.name,
            channel_type=export.type,
            total_records=len(export.messages),
            by_type=dict(by_type),
            imported=imported,
            skipped_duplicates=max(skipped, 0),
            errors=len(errors),
            date_first=export.first_date,
            date_last=export.last_date,
            records_by_year=dict(sorted(records_by_year.items())),
            media_total=media["media_total"],
            media_by_kind=media["media_by_kind"],
            media_present=media["media_present"],
            media_missing=media["media_missing"],
            media_not_exported=media["media_not_exported"],
            media_root=str(media_dir),
            warnings=media["warnings"],
        )

        batch.total_messages = len(export.messages)
        batch.imported_messages = imported
        batch.skipped_duplicates = max(skipped, 0)
        batch.error_count = len(errors)
        batch.media_referenced = media["media_total"]
        batch.report = report.model_dump(mode="json")
        batch.error = "; ".join(errors[:20]) if errors else None
        batch.status = "completed"
        batch.finished_at = datetime.now(UTC)

        if commit:
            await session.commit()
        else:
            await session.flush()

    except Exception as exc:
        await session.rollback()
        # Батч уже закоммичен на шаге 1 — просто помечаем сбой.
        await session.execute(
            ImportBatch.__table__.update()
            .where(ImportBatch.id == batch.id)
            .values(
                status="failed",
                error=str(exc)[:4000],
                finished_at=datetime.now(UTC),
            )
        )
        await session.commit()
        raise TelegramImportError(f"Импорт не выполнен: {exc}") from exc

    return batch


async def get_batch(session: AsyncSession, batch_id: uuid.UUID) -> ImportBatch | None:
    """Возвращает запуск импорта."""
    return await session.scalar(select(ImportBatch).where(ImportBatch.id == batch_id))


async def list_batches(
    session: AsyncSession, *, limit: int = 20, offset: int = 0
) -> list[ImportBatch]:
    """Список запусков импорта (новые сверху)."""
    result = await session.execute(
        select(ImportBatch).order_by(ImportBatch.created_at.desc()).limit(limit).offset(offset)
    )
    return list(result.scalars().all())


async def count_messages(session: AsyncSession, *, channel_id: uuid.UUID | None = None) -> int:
    """Количество импортированных сообщений."""
    stmt = select(func.count()).select_from(ImportedMessage)
    if channel_id is not None:
        stmt = stmt.where(ImportedMessage.channel_id == channel_id)
    return int((await session.execute(stmt)).scalar_one())


async def purge_channel_messages(session: AsyncSession, channel_id: uuid.UUID) -> int:
    """Удаляет сообщения канала (только для тестов/пересоздания)."""
    result = await session.execute(
        delete(ImportedMessage).where(ImportedMessage.channel_id == channel_id)
    )
    return int(result.rowcount or 0)
