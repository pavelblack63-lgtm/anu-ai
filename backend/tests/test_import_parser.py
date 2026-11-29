"""Unit-тесты парсера Telegram-архива.

Проверяют разбор реальных особенностей формата `result.json`
(см. app/schemas/telegram.py) без обращения к базе данных.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.schemas.telegram import TelegramMessage
from app.services.telegram_import import (
    NOT_EXPORTED_PLACEHOLDER,
    TelegramImportError,
    compute_sha256,
    detect_media_kind,
    flatten_text,
    load_export,
)
from tests.paths import REAL_EXPORT

# =====================================================================
# flatten_text
# =====================================================================


def test_flatten_plain_string() -> None:
    assert flatten_text("Привет") == "Привет"


def test_flatten_none() -> None:
    assert flatten_text(None) is None


def test_flatten_mixed_list() -> None:
    """`text` — смешанный список строк и сегментов-словарей."""
    text = [{"type": "phone", "text": "1566841945"}, ".pdf"]
    assert flatten_text(text) == "1566841945.pdf"


def test_flatten_list_of_dicts() -> None:
    text = [{"type": "bold", "text": "Жирный"}, {"type": "plain", "text": " обычный"}]
    assert flatten_text(text) == "Жирный обычный"


def test_flatten_falls_back_to_entities() -> None:
    """Если `text` отсутствует, используется каноничный `text_entities`."""
    entities = [{"type": "plain", "text": "Из сущностей"}]
    assert flatten_text(None, entities) == "Из сущностей"


def test_flatten_empty_list_returns_empty_string() -> None:
    assert flatten_text([]) == ""


def test_flatten_ignores_non_dict_segments() -> None:
    assert flatten_text([{"type": "x"}, 42, "ok"]) == "ok"


# =====================================================================
# detect_media_kind
# =====================================================================


def _msg(**kwargs: object) -> TelegramMessage:
    return TelegramMessage.model_validate({"id": 1, "date": "2024-01-01T00:00:00", **kwargs})


def test_media_none() -> None:
    assert detect_media_kind(_msg()) is None


def test_media_photo() -> None:
    kind, path = detect_media_kind(_msg(photo="photos/a.jpg"))
    assert kind == "photo"
    assert path == "photos/a.jpg"


def test_media_file_uses_media_type() -> None:
    kind, path = detect_media_kind(_msg(file="videos/a.mp4", media_type="video_file"))
    assert kind == "video_file"
    assert path == "videos/a.mp4"


def test_media_file_without_media_type_is_document() -> None:
    kind, path = detect_media_kind(_msg(file="docs/a.pdf"))
    assert kind == "document"
    assert path == "docs/a.pdf"


def test_media_placeholder_means_no_path() -> None:
    """Заглушка Telegram «файл не экспортирован» → путь None."""
    kind, path = detect_media_kind(_msg(file=NOT_EXPORTED_PLACEHOLDER, media_type="video_file"))
    assert kind == "video_file"
    assert path is None


def test_media_type_without_file() -> None:
    kind, path = detect_media_kind(_msg(media_type="voice_message"))
    assert kind == "voice_message"
    assert path is None


def test_thumbnail_is_not_media() -> None:
    """thumbnail — миниатюра, а не вложение."""
    assert detect_media_kind(_msg(thumbnail="photos/thumb.jpg")) is None


def test_photo_wins_over_file() -> None:
    kind, _ = detect_media_kind(_msg(photo="photos/a.jpg", file="docs/b.pdf"))
    assert kind == "photo"


# =====================================================================
# load_export на реальном архиве
# =====================================================================


@pytest.mark.skipif(not REAL_EXPORT.exists(), reason="реальный архив недоступен")
def test_load_real_export() -> None:
    export = load_export(REAL_EXPORT)

    assert export.id == 1224099327
    assert export.type == "public_channel"
    assert len(export.messages) == 2537

    # Фактические данные архива (docs/00-AUDIT.md §4.2)
    types = {}
    for m in export.messages:
        types[m.type] = types.get(m.type, 0) + 1
    assert types == {"message": 2517, "service": 20}

    assert export.first_date is not None
    assert export.first_date.year == 2020
    assert export.last_date is not None
    assert export.last_date.year == 2026


@pytest.mark.skipif(not REAL_EXPORT.exists(), reason="реальный архив недоступен")
def test_real_export_flatten_yields_text() -> None:
    """Flatten текста реального архива сохраняет содержимое без потерь.

    Фактическая структура архива (docs/00-AUDIT.md §4.2):
      * 2537 записей, из них 20 служебных (пустой текст) и 2 записи
        с `rich_message` (поля `text` нет вовсе);
      * у 1287 обычных сообщений текст отсутствует либо пуст
        (преимущественно вложения без подписи);
      * непустой читаемый текст получается у 1230 записей.
    """
    export = load_export(REAL_EXPORT)
    flat_texts = [flatten_text(m.text, m.text_entities) for m in export.messages]

    non_empty = sum(1 for t in flat_texts if t)
    assert non_empty == 1230

    # Ни одна строка-текст не потеряна при flatten
    for m, flat in zip(export.messages, flat_texts, strict=True):
        if isinstance(m.text, str):
            assert flat == m.text
        elif isinstance(m.text, list):
            # все кусочки списка присутствуют в результате по порядку
            for seg in m.text:
                piece = seg if isinstance(seg, str) else str(seg.get("text", ""))
                assert piece in (flat or "")

    # Ничего не выдумано: пусто ровно столько, сколько пусто в источнике
    assert len(flat_texts) == 2537
    assert 2537 - non_empty == 1307  # 20 service + 1287 пустых message


def test_load_export_missing_file(tmp_path: Path) -> None:
    with pytest.raises(TelegramImportError, match="не найден"):
        load_export(tmp_path / "nope.json")


def test_load_export_invalid_json(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{ not json", encoding="utf-8")
    with pytest.raises(TelegramImportError, match="Некорректный JSON"):
        load_export(bad)


def test_load_export_wrong_structure(tmp_path: Path) -> None:
    bad = tmp_path / "wrong.json"
    bad.write_text('{"foo": 1}', encoding="utf-8")
    with pytest.raises(TelegramImportError, match="Некорректная структура"):
        load_export(bad)


# =====================================================================
# compute_sha256
# =====================================================================


def test_compute_sha256(tmp_path: Path) -> None:
    f = tmp_path / "x.bin"
    f.write_bytes(b"hello")
    # sha256("hello")
    assert compute_sha256(f) == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"


@pytest.mark.skipif(not REAL_EXPORT.exists(), reason="реальный архив недоступен")
def test_real_export_sha256_is_stable() -> None:
    """SHA-256 реального архива — детерминирован (для идемпотентности импорта)."""
    first = compute_sha256(REAL_EXPORT)
    second = compute_sha256(REAL_EXPORT)
    assert first == second
    assert len(first) == 64
