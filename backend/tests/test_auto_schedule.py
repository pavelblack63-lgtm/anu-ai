"""Автослот при одобрении: пост без времени получает ближайший слот сетки."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.config import get_settings
from app.domain.models import Channel, User
from app.services.auth import create_owner
from app.services.posts import (
    PostService,
    next_slot_utc,
    parse_auto_slots,
)

MSK = ZoneInfo("Europe/Moscow")


def test_parse_auto_slots_skips_garbage() -> None:
    assert parse_auto_slots("10:00, 13:30, bad, 25:00, 9:05") == [(9, 5), (10, 0), (13, 30)]
    assert parse_auto_slots("") == []


def test_next_slot_utc_picks_nearest_and_respects_lead_and_busy() -> None:
    slots = [(10, 0), (13, 0), (16, 0), (19, 0)]
    # 11:40 МСК (+3) → ближайший слот 13:00 МСК = 10:00 UTC
    now = datetime(2026, 12, 20, 8, 40, tzinfo=UTC)
    slot = next_slot_utc(now, slots, MSK, timedelta(minutes=30), set())
    assert slot == datetime(2026, 12, 20, 10, 0, tzinfo=UTC)

    # Слот занят другим постом → следующий
    busy = {datetime(2026, 12, 20, 10, 0, tzinfo=UTC)}
    slot2 = next_slot_utc(now, slots, MSK, timedelta(minutes=30), busy)
    assert slot2 == datetime(2026, 12, 20, 13, 0, tzinfo=UTC)

    # До слота меньше min_lead → переносится на следующий день
    late = datetime(2026, 12, 20, 15, 50, tzinfo=UTC)  # 18:50 МСК
    slot3 = next_slot_utc(late, slots, MSK, timedelta(minutes=30), set())
    assert slot3 == datetime(2026, 12, 21, 7, 0, tzinfo=UTC)  # 10:00 МСК 21-го


@pytest.fixture(autouse=True)
def configured_publish_target(monkeypatch):
    # Согласование тестового адресата; без токена и реальной отправки.
    monkeypatch.setattr(get_settings(), "telegram_publish_channel", "@test")


async def _channel(session) -> Channel:
    channel = Channel(telegram_id=1224099333, title="MANU-AUTO", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    return channel


async def _owner(session) -> User:
    owner = await create_owner(session, email="owner-auto@example.com", password="secret123")
    await session.flush()
    return owner


async def test_approve_assigns_auto_slot_and_schedules(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)

    post, _ = await service.create(channel_id=channel.id, title="Без времени", content="Текст")
    await service.submit(post.id)
    await service.approve(post.id, owner)
    assert post.status == "APPROVED"
    assert post.scheduled_at is not None

    approval = await service.active_approval(post.id)
    assert approval is not None and approval.scheduled_at == post.scheduled_at

    scheduled = await service.auto_schedule_after_approval(post.id)
    assert scheduled.status == "SCHEDULED"
    allowed, _ = await service.publish_check(post.id)
    assert allowed is True


async def test_schedule_does_not_change_approved_time(db_session) -> None:
    """Инвариант approval: время, зафиксированное при одобрении, не меняется."""
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)

    post, _ = await service.create(channel_id=channel.id, title="Инвариант", content="Текст")
    await service.submit(post.id)
    await service.approve(post.id, owner)
    approval = await service.active_approval(post.id)
    assert approval is not None
    fixed_time = approval.scheduled_at
    assert fixed_time == post.scheduled_at

    await service.auto_schedule_after_approval(post.id)
    assert post.status == "SCHEDULED"
    assert approval.scheduled_at == fixed_time
    assert post.scheduled_at == fixed_time


async def test_legacy_approved_without_time_stays_approved(db_session) -> None:
    """Пост без времени (старые данные/автослот выключен) остаётся APPROVED."""
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)

    post, _ = await service.create(channel_id=channel.id, title="Без времени", content="Текст")
    await service.submit(post.id)
    approval = await service.approve(post.id, owner)
    # эмулируем старое согласование, выданное без времени
    post.scheduled_at = None
    approval.scheduled_at = None
    await db_session.flush()

    result = await service.auto_schedule_after_approval(post.id)
    assert result.status == "APPROVED"
    assert approval.scheduled_at is None
    assert post.scheduled_at is None


async def test_second_approved_post_gets_next_free_slot(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)

    first, _ = await service.create(channel_id=channel.id, title="Первый", content="A")
    await service.submit(first.id)
    await service.approve(first.id, owner)
    await service.auto_schedule_after_approval(first.id)

    second, _ = await service.create(channel_id=channel.id, title="Второй", content="B")
    await service.submit(second.id)
    await service.approve(second.id, owner)
    await service.auto_schedule_after_approval(second.id)

    assert second.status == "SCHEDULED"
    assert second.scheduled_at > first.scheduled_at
    assert second.scheduled_at - first.scheduled_at >= timedelta(hours=1)


async def test_auto_schedule_disabled_keeps_approved_without_time(db_session, monkeypatch) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)
    monkeypatch.setattr(get_settings(), "auto_schedule_enabled", False)

    post, _ = await service.create(channel_id=channel.id, title="Без времени", content="Текст")
    await service.submit(post.id)
    await service.approve(post.id, owner)
    assert post.scheduled_at is None
    await service.auto_schedule_after_approval(post.id)
    assert post.status == "APPROVED"


def test_settings_reject_invalid_auto_schedule() -> None:
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(auto_schedule_timezone="Mars/Olympus")
    with pytest.raises(ValidationError):
        Settings(auto_schedule_slots="25:00,10:00")
    with pytest.raises(ValidationError):
        Settings(auto_schedule_slots="10:00;13:00")
    with pytest.raises(ValidationError):
        Settings(auto_schedule_min_lead_minutes=-5)


def test_settings_normalizes_auto_schedule() -> None:
    from app.core.config import Settings

    settings = Settings(auto_schedule_slots=" 9:00, 13:5 ", auto_schedule_timezone="UTC")
    assert settings.auto_schedule_slots == "09:00,13:05"
    assert settings.auto_schedule_timezone == "UTC"


async def test_next_auto_slot_takes_advisory_lock(db_session) -> None:
    from sqlalchemy import event

    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    bind = db_session.sync_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        slot = await PostService(db_session).next_auto_slot()
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert slot is not None
    assert any("pg_advisory_xact_lock" in stmt for stmt in statements)
