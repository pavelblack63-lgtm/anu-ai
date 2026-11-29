"""Пути, используемые тестами.

Вынесено отдельно, чтобы тесты не импортировали `conftest` напрямую.
"""

from __future__ import annotations

from pathlib import Path

# backend/
BACKEND_ROOT = Path(__file__).resolve().parents[1]
# manu-ai/
REPO_ROOT = BACKEND_ROOT.parent

# Реальный архив канала (исходные данные — не удалять)
REAL_EXPORT = REPO_ROOT / "data" / "import" / "source" / "result.json"

# Оригинальный экспорт Telegram Desktop — там лежат фотографии
ORIGINAL_EXPORT = Path("/config/Downloads/Telegram Desktop/ChatExport_2026-11-23 (1)")

# Директория данных PostgreSQL для встраиваемого сервера
PGDATA = Path("/tmp/manu-pgdata")

# Имя тестовой базы (отдельно от разработческой)
TEST_DB = "manu_test"
