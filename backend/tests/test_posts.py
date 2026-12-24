"""Тесты публикаций и approval-движка (Этап 7).

Проверяют критические инварианты §17:
  * DRAFT/REJECTED/CANCELLED нельзя публиковать;
  * APPROVED с другим hash нельзя публиковать;
  * изменение текста/медиа/даты сбрасывает согласование;
  * согласовывать может только OWNER;
  * версии неизменяемы.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import Approval, Channel, Post, PostVersion, User
from app.services.auth import create_owner, create_user
from app.services.posts import (
    ApprovalPermissionError,
    PostService,
    PostStateError,
    PublishBlocked,
)


@pytest.fixture(autouse=True)
def configured_publish_target(monkeypatch):
    # Согласование тестового адресата; без токена и реальной отправки.
    monkeypatch.setattr(get_settings(), "telegram_publish_channel", "@test")


async def _channel(session) -> Channel:
    channel = Channel(telegram_id=1224099327, title="MANU", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    return channel


async def _owner(session) -> User:
    owner = await create_owner(session, email="owner@example.com", password="secret123")
    await session.flush()
    return owner


async def _editor(session) -> User:
    user = await create_user(
        session,
        email="editor@example.com",
        display_name="Editor",
        password="secret123",
        role_codes=["EDITOR"],
    )
    await session.flush()
    return user


def _token(user: User) -> str:
    settings = get_settings()
    token, _ = create_access_token(
        user.id,
        secret=settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
        expires_minutes=30,
    )
    return token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# =====================================================================
# Сервис: жизненный цикл
# =====================================================================


async def test_draft_is_not_publishable(db_session) -> None:
    channel = await _channel(db_session)
    service = PostService(db_session)
    post, version = await service.create(channel_id=channel.id, title="Пост", content="Текст")
    await db_session.flush()

    assert post.status == "DRAFT"
    assert version.version_number == 1
    assert len(version.content_hash) == 64

    allowed, reason = await service.publish_check(post.id)
    assert allowed is False
    assert "DRAFT" in reason


async def test_owner_approval_makes_publishable(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)

    post, version = await service.create(channel_id=channel.id, title="Пост", content="Текст")
    await service.submit(post.id)
    approval = await service.approve(post.id, owner)
    await db_session.flush()

    assert post.status == "APPROVED"
    assert approval.status == "active"
    assert approval.content_hash == version.content_hash
    allowed, _ = await service.publish_check(post.id)
    assert allowed is True


async def test_only_owner_can_approve(db_session) -> None:
    channel = await _channel(db_session)
    editor = await _editor(db_session)
    service = PostService(db_session)

    post, _ = await service.create(channel_id=channel.id, title="Т", content="Т")
    await service.submit(post.id)

    with pytest.raises(ApprovalPermissionError):
        await service.approve(post.id, editor)


async def test_content_change_invalidates_approval(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)

    post, v1 = await service.create(channel_id=channel.id, title="Т", content="A")
    await service.submit(post.id)
    await service.approve(post.id, owner)
    await db_session.flush()

    # Редактирование создаёт v2 и сбрасывает approval
    post, v2 = await service.update_content(post.id, content="B")
    await db_session.flush()

    assert post.status == "DRAFT"
    assert v2.version_number == 2
    assert v2.content_hash != v1.content_hash
    assert await service.active_approval(post.id) is None

    # Старая версия не изменилась
    old = await db_session.scalar(select(PostVersion).where(PostVersion.id == v1.id))
    assert old is not None and old.content == "A"

    allowed, reason = await service.publish_check(post.id)
    assert allowed is False
    assert "DRAFT" in reason


async def test_media_change_invalidates_approval(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)

    post, _ = await service.create(channel_id=channel.id, title="Т", content="A", media_ids=[])
    await service.submit(post.id)
    await service.approve(post.id, owner)

    post, _ = await service.update_content(post.id, media_ids=[str(uuid.uuid4())])
    await db_session.flush()

    assert post.status == "DRAFT"
    assert await service.active_approval(post.id) is None
    allowed, _ = await service.publish_check(post.id)
    assert allowed is False


async def test_schedule_change_invalidates_approval(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)
    when = datetime.now(UTC) + timedelta(days=1)

    post, _ = await service.create(channel_id=channel.id, title="Т", content="A", scheduled_at=when)
    await service.submit(post.id)
    await service.approve(post.id, owner)
    assert (await service.publish_check(post.id))[0] is True

    # Перенос времени аннулирует согласование
    post = await service.set_schedule(post.id, when + timedelta(hours=2))
    await db_session.flush()
    assert post.status == "DRAFT"
    assert await service.active_approval(post.id) is None
    allowed, reason = await service.publish_check(post.id)
    assert allowed is False
    assert "DRAFT" in reason


async def test_mark_scheduled_without_time_change(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)
    when = datetime.now(UTC) + timedelta(days=1)

    post, _ = await service.create(channel_id=channel.id, title="Т", content="A", scheduled_at=when)
    await service.submit(post.id)
    await service.approve(post.id, owner)
    post = await service.mark_scheduled(post.id)

    assert post.status == "SCHEDULED"
    assert (await service.publish_check(post.id))[0] is True


async def test_hash_tampering_blocks_publish(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)

    post, _ = await service.create(channel_id=channel.id, title="Т", content="A")
    await service.submit(post.id)
    approval = await service.approve(post.id, owner)
    await db_session.flush()

    # Имитируем подмену согласованного хэша
    await db_session.execute(
        update(Approval).where(Approval.id == approval.id).values(content_hash="deadbeef")
    )
    await db_session.flush()

    allowed, reason = await service.publish_check(post.id)
    assert allowed is False
    assert "Хэш" in reason


async def test_version_content_tampering_blocks_publish(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)
    post, version = await service.create(
        channel_id=channel.id, title="Оригинал", content="Одобренный текст"
    )
    await service.submit(post.id)
    await service.approve(post.id, owner)

    # Имитируем прямую порчу JSONB/БД в обход неизменяемого API версий.
    await db_session.execute(
        update(PostVersion).where(PostVersion.id == version.id).values(content="Подменённый текст")
    )
    await db_session.flush()

    allowed, reason = await service.publish_check(post.id)
    assert allowed is False
    assert "content_hash" in reason


async def test_cancel_blocks_publish(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)

    post, _ = await service.create(channel_id=channel.id, title="Т", content="A")
    await service.submit(post.id)
    await service.approve(post.id, owner)
    post = await service.cancel(post.id)
    await db_session.flush()

    assert post.status == "CANCELLED"
    assert await service.active_approval(post.id) is None
    allowed, reason = await service.publish_check(post.id)
    assert allowed is False
    assert "CANCELLED" in reason


async def test_submit_from_invalid_state(db_session) -> None:
    channel = await _channel(db_session)
    service = PostService(db_session)
    post, _ = await service.create(channel_id=channel.id, title="Т", content="A")
    await service.submit(post.id)
    with pytest.raises(PostStateError):
        await service.submit(post.id)


async def test_publish_blocked_raises(db_session) -> None:
    channel = await _channel(db_session)
    service = PostService(db_session)
    post, _ = await service.create(channel_id=channel.id, title="Т", content="A")
    with pytest.raises(PublishBlocked):
        await service.assert_publishable(post.id)


# =====================================================================
# API
# =====================================================================


async def test_dashboard_approval_rejects_stale_displayed_target_or_version(
    db_session, api_client
) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)
    post, initial = await service.create(channel_id=channel.id, title="Т", content="A")
    await service.submit(post.id)
    _, latest = await service.update_content(post.id, content="B")
    await service.submit(post.id)
    await db_session.commit()
    url = f"/api/v1/posts/{post.id}/approve"
    headers = _auth(_token(owner))

    stale_version = await api_client.post(
        url, json={"expected_version_id": str(initial.id), "expected_telegram_target": "@test"},
        headers=headers,
    )
    assert stale_version.status_code == 409
    wrong_target = await api_client.post(
        url, json={"expected_version_id": str(latest.id), "expected_telegram_target": "@other"},
        headers=headers,
    )
    assert wrong_target.status_code == 409
    assert await service.active_approval(post.id) is None

    correct = await api_client.post(
        url, json={"expected_version_id": str(latest.id), "expected_telegram_target": "@TEST"},
        headers=headers,
    )
    assert correct.status_code == 200, correct.text
    assert correct.json()["approval"]["telegram_target"] == "@test"
    assert correct.json()["approval"]["post_version_id"] == str(latest.id)


async def test_posts_api_flow(db_session, api_client) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    editor = await _editor(db_session)
    await db_session.commit()

    owner_token = _token(owner)
    editor_token = _token(editor)
    when = (datetime.now(UTC) + timedelta(days=2)).isoformat()

    # Создание
    resp = await api_client.post(
        "/api/v1/posts",
        json={
            "channel_id": str(channel.id),
            "title": "Капсула на осень",
            "content": "Текст публикации",
            "scheduled_at": when,
        },
        headers=_auth(owner_token),
    )
    assert resp.status_code == 201, resp.text
    post = resp.json()
    post_id = post["id"]
    assert post["status"] == "DRAFT"
    assert post["current_version"]["version_number"] == 1

    # Нельзя одобрить черновик
    resp = await api_client.post(f"/api/v1/posts/{post_id}/approve", headers=_auth(owner_token))
    assert resp.status_code == 409

    # На согласование → одобрение
    resp = await api_client.post(f"/api/v1/posts/{post_id}/submit", headers=_auth(owner_token))
    assert resp.status_code == 200
    assert resp.json()["status"] == "IN_REVIEW"

    # Редактор не может одобрить
    resp = await api_client.post(f"/api/v1/posts/{post_id}/approve", headers=_auth(editor_token))
    assert resp.status_code == 403

    resp = await api_client.post(f"/api/v1/posts/{post_id}/approve", headers=_auth(owner_token))
    assert resp.status_code == 200, resp.text
    # Одобрение с временем сразу переводит публикацию в SCHEDULED
    assert resp.json()["status"] == "SCHEDULED"
    assert resp.json()["approval"]["status"] == "active"

    # Проверка публикации
    resp = await api_client.get(
        f"/api/v1/posts/{post_id}/publish-check", headers=_auth(owner_token)
    )
    assert resp.json()["allowed"] is True

    # Правка → новая версия и сброс approval
    resp = await api_client.put(
        f"/api/v1/posts/{post_id}",
        json={"content": "Изменённый текст"},
        headers=_auth(owner_token),
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "DRAFT"
    assert resp.json()["current_version"]["version_number"] == 2
    assert resp.json()["approval"] is None

    resp = await api_client.get(
        f"/api/v1/posts/{post_id}/publish-check", headers=_auth(owner_token)
    )
    assert resp.json()["allowed"] is False

    # Версии
    resp = await api_client.get(f"/api/v1/posts/{post_id}/versions", headers=_auth(owner_token))
    assert resp.status_code == 200
    assert len(resp.json()) == 2

    # Календарь содержит публикацию
    resp = await api_client.get("/api/v1/calendar", headers=_auth(owner_token))
    assert resp.status_code == 200
    assert any(item["id"] == post_id for item in resp.json())


async def test_posts_api_requires_owner_for_approval(db_session, api_client) -> None:
    channel = await _channel(db_session)
    editor = await _editor(db_session)
    await db_session.commit()
    editor_token = _token(editor)

    resp = await api_client.post(
        "/api/v1/posts",
        json={"channel_id": str(channel.id), "title": "Т", "content": "A"},
        headers=_auth(editor_token),
    )
    assert resp.status_code == 201
    post_id = resp.json()["id"]
    await api_client.post(f"/api/v1/posts/{post_id}/submit", headers=_auth(editor_token))

    resp = await api_client.post(f"/api/v1/posts/{post_id}/approve", headers=_auth(editor_token))
    assert resp.status_code == 403


async def test_posts_api_unknown_post(api_client) -> None:
    resp = await api_client.get(f"/api/v1/posts/{uuid.uuid4()}")
    assert resp.status_code == 404


async def test_version_count_in_db(db_session) -> None:
    channel = await _channel(db_session)
    service = PostService(db_session)
    post, _ = await service.create(channel_id=channel.id, title="Т", content="A")
    await service.update_content(post.id, content="B")
    await service.update_content(post.id, content="C")
    await db_session.commit()

    count = await db_session.scalar(
        select(func.count()).select_from(PostVersion).where(PostVersion.post_id == post.id)
    )
    assert count == 3
    stored = await db_session.scalar(select(Post))
    assert stored is not None


async def test_editor_doc_persisted_and_not_in_hash(db_session) -> None:
    channel = await _channel(db_session)
    service = PostService(db_session)
    doc_v1 = {"type": "doc", "content": [{"type": "paragraph"}]}
    doc_v2 = {
        "type": "doc",
        "content": [{"type": "paragraph", "attrs": {"textAlign": "left"}}],
    }

    _, v1 = await service.create(
        channel_id=channel.id,
        title="Т",
        content="A",
        editor_doc=doc_v1,
    )
    _, v2 = await service.update_content(post_id=v1.post_id, content="A", editor_doc=doc_v2)
    await db_session.flush()

    assert v1.editor_doc == doc_v1
    assert v2.editor_doc == doc_v2
    # editor_doc — артефакт редактирования, хэш считается по видимому контенту
    assert v2.content_hash == v1.content_hash
