"""Интеграционные тесты сервиса импорта на реальном архиве канала.

Проверяют:
  * корректность отчёта (только фактические данные, §5.5);
  * идемпотентность повторного импорта;
  * дедупликацию и сохранение оригинала записи.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.domain.models import Channel, ImportedMessage, MediaAsset
from app.services.telegram_import import (
    TelegramImportError,
    count_messages,
    get_batch,
    import_export,
    list_batches,
)
from tests.paths import ORIGINAL_EXPORT, REAL_EXPORT

pytestmark = pytest.mark.skipif(not REAL_EXPORT.exists(), reason="реальный архив недоступен")


async def test_import_real_archive(db_session) -> None:
    """Реальный архив импортируется полностью, без ошибок."""
    batch = await import_export(db_session, REAL_EXPORT, media_root=ORIGINAL_EXPORT)

    assert batch.status == "completed"
    assert batch.total_messages == 2537
    assert batch.imported_messages == 2537
    assert batch.error_count == 0
    assert batch.error is None
    assert batch.finished_at is not None

    # Канал создан и совпадает с экспортом
    channel = await db_session.scalar(select(Channel))
    assert channel is not None
    assert channel.telegram_id == 1224099327
    assert channel.channel_type == "public_channel"

    # В БД ровно 2537 сообщений
    assert await count_messages(db_session) == 2537


async def test_import_report_contains_only_real_data(db_session) -> None:
    """Отчёт отражает фактические данные архива, без выдумок (§5.5)."""
    batch = await import_export(db_session, REAL_EXPORT, media_root=ORIGINAL_EXPORT)
    report = batch.report
    assert report is not None

    assert report["total_records"] == 2537
    assert report["by_type"] == {"message": 2517, "service": 20}
    assert report["imported"] == 2537
    assert report["errors"] == 0

    # Период соответствует экспорту
    assert report["date_first"].startswith("2020-04-01")
    assert report["date_last"].startswith("2026-11-23")

    # Распределение по годам суммируется в total_records
    assert sum(report["records_by_year"].values()) == 2537
    # Нет выдуманных годов — только реально присутствующие
    assert set(report["records_by_year"]) == {"2020", "2022", "2024", "2025", "2026"}

    # Медиа: сумма по типам = общее число ссылок
    assert sum(report["media_by_kind"].values()) == report["media_total"] == 2113
    assert report["media_by_kind"]["photo"] == 2015
    # present + missing == total
    assert report["media_present"] + report["media_missing"] == report["media_total"]
    assert report["media_not_exported"] == 98

    # SHA-256 источника — 64 символа
    assert len(report["source_sha256"]) == 64

    # Предупреждения фактические (архив без видео/голосовых)
    warnings_lower = [w.lower() for w in report["warnings"]]
    assert any("не-фото" in w for w in warnings_lower)


async def test_import_is_idempotent(db_session) -> None:
    """Повторный импорт не создаёт дубликатов (§17 — повтор не создаёт второй пост)."""
    first = await import_export(db_session, REAL_EXPORT, media_root=ORIGINAL_EXPORT)
    assert first.imported_messages == 2537

    msg_count = await count_messages(db_session)
    media_count = int(
        (await db_session.execute(select(func.count()).select_from(MediaAsset))).scalar_one()
    )
    assert media_count == 2113

    # Второй запуск
    second = await import_export(db_session, REAL_EXPORT, media_root=ORIGINAL_EXPORT)
    assert second.status == "completed"
    assert second.imported_messages == 0, "повторный импорт не должен вставлять новые строки"
    assert second.skipped_duplicates == 2537

    # Ничего не задвоилось
    assert await count_messages(db_session) == msg_count
    assert (
        int((await db_session.execute(select(func.count()).select_from(MediaAsset))).scalar_one())
        == media_count
    )

    # Два батча в истории запусков
    batches = await list_batches(db_session)
    assert len(batches) == 2
    assert batches[0].id != batches[1].id

    # Уникальность сообщений гарантирована UNIQUE(channel_id, telegram_message_id)
    dup = await db_session.execute(
        select(ImportedMessage.channel_id, ImportedMessage.telegram_message_id)
        .group_by(ImportedMessage.channel_id, ImportedMessage.telegram_message_id)
        .having(func.count() > 1)
    )
    assert dup.all() == []


async def test_messages_preserve_original_and_flatten_text(db_session) -> None:
    """Текст развёрнут, а оригинал записи сохранён без потерь."""
    await import_export(db_session, REAL_EXPORT, media_root=ORIGINAL_EXPORT)

    # Сообщение с текстом
    msg = await db_session.scalar(
        select(ImportedMessage)
        .where(ImportedMessage.text.is_not(None))
        .order_by(ImportedMessage.date)
        .limit(1)
    )
    assert msg is not None
    assert msg.raw is not None
    assert msg.raw["id"] == msg.telegram_message_id

    # Сообщение с entities: текст — строка, raw содержит сегменты
    with_entities = await db_session.scalar(
        select(ImportedMessage).where(ImportedMessage.text.is_not(None)).limit(1)
    )
    assert isinstance(with_entities.text, str)

    # Оригинал восстановим: поле text в raw либо строка, либо список
    raw_text = with_entities.raw.get("text")
    assert raw_text is None or isinstance(raw_text, (str, list))

    # Служебные сообщения тоже импортированы
    service_count = int(
        (
            await db_session.execute(
                select(func.count())
                .select_from(ImportedMessage)
                .where(ImportedMessage.message_type == "service")
            )
        ).scalar_one()
    )
    assert service_count == 20


async def test_media_statuses_are_accurate(db_session) -> None:
    """Статусы медиа соответствию реальному наличию файлов."""
    await import_export(db_session, REAL_EXPORT, media_root=ORIGINAL_EXPORT)

    rows = await db_session.execute(
        select(MediaAsset.status, func.count()).group_by(MediaAsset.status)
    )
    counts = {k: int(v) for k, v in rows.all()}

    # Всего 2113 ссылок
    assert sum(counts.values()) == 2113
    # 98 файлов не экспортированы (заглушка Telegram)
    assert counts.get("not_exported", 0) == 98
    # Остальные либо найдены в оригинальном экспорте, либо отсутствуют
    assert counts.get("present", 0) == 2010
    assert counts.get("missing", 0) == 5


async def test_get_batch_and_list_batches(db_session) -> None:
    batch = await import_export(db_session, REAL_EXPORT, media_root=ORIGINAL_EXPORT)

    found = await get_batch(db_session, batch.id)
    assert found is not None
    assert found.id == batch.id

    missing = await get_batch(db_session, uuid.uuid4())
    assert missing is None


async def test_missing_file_raises(db_session) -> None:
    with pytest.raises(TelegramImportError, match="не найден"):
        await import_export(db_session, "/nonexistent/result.json")
