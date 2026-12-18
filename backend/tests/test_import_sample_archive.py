"""Этап 9: документация и тесты импорта Telegram-архива.

Синтетический архив `tests/fixtures/sample_export.json` — публичный аналог
реального `result.json`: те же структуры, вымышленные данные.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.domain.models import Channel, ImportedMessage
from app.services.telegram_import import (
    TelegramImportError,
    count_messages,
    import_export,
    load_export,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sample_export.json"
REPO_ROOT = Path(__file__).resolve().parents[2]


def test_fixture_archive_is_valid() -> None:
    export = load_export(FIXTURE)

    assert export.name == "MANU Sample Channel"
    assert export.type == "public_channel"
    assert export.id == 999000111
    assert len(export.messages) == 3


async def test_sample_archive_imports(db_session) -> None:
    batch = await import_export(db_session, FIXTURE)

    assert batch.status == "completed"
    assert batch.total_messages == 3
    assert batch.imported_messages == 3
    assert batch.error_count == 0
    assert batch.error is None

    channel = await db_session.scalar(select(Channel).where(Channel.telegram_id == 999000111))
    assert channel is not None
    assert await count_messages(db_session) == 3


async def test_sample_reimport_is_idempotent(db_session) -> None:
    first = await import_export(db_session, FIXTURE)
    assert first.imported_messages == 3

    second = await import_export(db_session, FIXTURE)

    assert second.status == "completed"
    assert second.imported_messages == 0
    assert second.skipped_duplicates == 3
    assert await count_messages(db_session) == 3

    dup = await db_session.execute(
        select(ImportedMessage.channel_id, ImportedMessage.telegram_message_id)
        .group_by(ImportedMessage.channel_id, ImportedMessage.telegram_message_id)
        .having(func.count() > 1)
    )
    assert dup.all() == []


def test_missing_file_has_clear_error(tmp_path: Path) -> None:
    with pytest.raises(TelegramImportError, match="Файл не найден"):
        load_export(tmp_path / "result.json")


def test_invalid_json_and_structure_are_controlled(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(TelegramImportError, match="Некорректный JSON"):
        load_export(broken)

    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"messages": "nope"}), encoding="utf-8")
    with pytest.raises(TelegramImportError, match="Некорректная структура архива"):
        load_export(wrong)


def test_private_exports_are_excluded_from_git() -> None:
    if not (REPO_ROOT / ".git").exists():
        pytest.skip("git-репозиторий недоступен (например, внутри контейнера)")

    for name in ("result.json", "result.tme_scrape.json", "ChatExport.zip"):
        path = f"data/import/source/{name}"
        result = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "check-ignore", "-q", path],
            capture_output=True,
        )
        assert result.returncode == 0, f"{path} не исключён из Git"

    tracked = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "data/import/source"],
        capture_output=True,
        text=True,
    )
    assert tracked.stdout.strip().splitlines() == ["data/import/source/.gitkeep"]


def test_archive_documentation_exists() -> None:
    doc = REPO_ROOT / "docs" / "TELEGRAM_ARCHIVE.md"
    if not doc.is_file():
        pytest.skip("docs недоступны внутри контейнера backend")

    text = doc.read_text(encoding="utf-8")
    for needle in ("data/import/source/result.json", "/api/v1/import", "Файл не найден"):
        assert needle in text
