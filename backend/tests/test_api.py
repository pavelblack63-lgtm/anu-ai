"""Тесты REST API первого вертикального среза.

Сценарий §22 шаг 7: импорт Telegram JSON → PostgreSQL → просмотр истории
→ отчёт импорта.
"""

from __future__ import annotations

import pytest

from tests.paths import ORIGINAL_EXPORT, REAL_EXPORT


async def test_health(api_client) -> None:
    resp = await api_client.get("/api/v1/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["database"] == "ok"
    assert data["app"] == "MANU AI"


async def test_health_live_and_ready(api_client) -> None:
    live = await api_client.get("/api/v1/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "alive"

    ready = await api_client.get("/api/v1/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ok"


async def test_root(api_client) -> None:
    resp = await api_client.get("/")
    assert resp.status_code == 200
    assert resp.json()["app"] == "MANU AI"


async def test_messages_empty_before_import(api_client) -> None:
    resp = await api_client.get("/api/v1/messages")
    assert resp.status_code == 200
    data = resp.json()
    assert data["items"] == []
    assert data["meta"]["total"] == 0
    assert data["meta"]["has_more"] is False


@pytest.mark.skipif(not REAL_EXPORT.exists(), reason="реальный архив недоступен")
async def test_full_vertical_slice(api_client) -> None:
    """Полный срез: импорт → отчёт → история → каналы → статистика."""

    # 1) Импорт
    resp = await api_client.post(
        "/api/v1/import",
        params={"media_root": str(ORIGINAL_EXPORT)},
    )
    assert resp.status_code == 200, resp.text
    batch = resp.json()
    assert batch["status"] == "completed"
    assert batch["total_messages"] == 2537
    assert batch["imported_messages"] == 2537
    assert batch["error_count"] == 0
    batch_id = batch["id"]

    # 2) Отчёт импорта
    resp = await api_client.get(f"/api/v1/import/batches/{batch_id}/report")
    assert resp.status_code == 200
    report = resp.json()
    assert report["total_records"] == 2537
    assert report["by_type"] == {"message": 2517, "service": 20}
    assert sum(report["records_by_year"].values()) == 2537
    assert report["media_total"] == 2113
    assert report["media_present"] + report["media_missing"] == 2113

    # 3) Список запусков импорта
    resp = await api_client.get("/api/v1/import/batches")
    assert resp.status_code == 200
    assert len(resp.json()) == 1

    # 4) История сообщений — первая страница
    resp = await api_client.get("/api/v1/messages", params={"limit": 50})
    assert resp.status_code == 200
    page = resp.json()
    assert len(page["items"]) == 50
    assert page["meta"]["total"] == 2537
    assert page["meta"]["limit"] == 50
    assert page["meta"]["has_more"] is True

    # Сообщения отсортированы по дате (новые сверху)
    dates = [item["date"] for item in page["items"]]
    assert dates == sorted(dates, reverse=True)

    # 5) Пагинация: смещение работает
    resp = await api_client.get("/api/v1/messages", params={"limit": 10, "offset": 2530})
    assert resp.status_code == 200
    tail = resp.json()
    assert len(tail["items"]) == 7
    assert tail["meta"]["has_more"] is False

    # 6) Фильтр по типу
    resp = await api_client.get(
        "/api/v1/messages", params={"message_type": "service", "limit": 100}
    )
    assert resp.status_code == 200
    assert resp.json()["meta"]["total"] == 20

    # 7) Поиск по тексту
    resp = await api_client.get("/api/v1/messages", params={"search": "гардероб", "limit": 5})
    assert resp.status_code == 200
    assert resp.json()["meta"]["total"] > 0

    # 8) Детали сообщения + оригинальная запись
    msg_id = page["items"][0]["id"]
    resp = await api_client.get(f"/api/v1/messages/{msg_id}")
    assert resp.status_code == 200
    assert resp.json()["id"] == msg_id

    resp = await api_client.get(f"/api/v1/messages/{msg_id}/raw")
    assert resp.status_code == 200
    assert "id" in resp.json()

    # 9) Каналы
    resp = await api_client.get("/api/v1/channels")
    assert resp.status_code == 200
    channels = resp.json()
    assert len(channels) == 1
    assert channels[0]["telegram_id"] == 1224099327
    channel_id = channels[0]["id"]

    # 10) Статистика канала — фактические числа
    resp = await api_client.get(f"/api/v1/channels/{channel_id}/stats")
    assert resp.status_code == 200
    stats = resp.json()
    assert stats["total_messages"] == 2537
    assert stats["by_type"] == {"message": 2517, "service": 20}
    assert stats["date_first"].startswith("2020-04-01")
    assert stats["date_last"].startswith("2026-11-23")

    # 11) Идемпотентность через API: повторный импорт не добавляет сообщений
    resp = await api_client.post(
        "/api/v1/import",
        params={"media_root": str(ORIGINAL_EXPORT)},
    )
    assert resp.status_code == 200
    assert resp.json()["imported_messages"] == 0
    assert resp.json()["skipped_duplicates"] == 2537

    resp = await api_client.get("/api/v1/messages", params={"limit": 1})
    assert resp.json()["meta"]["total"] == 2537


async def test_messages_invalid_date_returns_422(api_client) -> None:
    resp = await api_client.get("/api/v1/messages", params={"date_from": "not-a-date"})
    assert resp.status_code == 422


async def test_message_not_found(api_client) -> None:
    resp = await api_client.get("/api/v1/messages/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


async def test_channel_not_found(api_client) -> None:
    resp = await api_client.get("/api/v1/channels/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


async def test_import_missing_file_returns_400(api_client) -> None:
    resp = await api_client.post("/api/v1/import", params={"path": "/nonexistent/result.json"})
    assert resp.status_code == 400


async def test_page_size_is_capped(api_client) -> None:
    """`limit` ограничен page_size_max — нельзя выгрузить всё разом."""
    from app.core.config import get_settings

    settings = get_settings()
    resp = await api_client.get("/api/v1/messages", params={"limit": settings.page_size_max + 1000})
    # FastAPI принимает limit без верхней границы, но сервис ограничивает
    assert resp.status_code == 200
    assert resp.json()["meta"]["limit"] == settings.page_size_max
