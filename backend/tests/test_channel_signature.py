"""Подпись автора канала: применение к версиям поста."""

from __future__ import annotations

from app.domain.models import Channel
from app.services.posts import PostService, apply_signature

SIG = "— Екатерина, @katproductolog"


def test_apply_signature_is_idempotent() -> None:
    assert apply_signature("Текст", SIG) == f"Текст\n\n{SIG}"
    assert apply_signature(f"Текст\n\n{SIG}", SIG) == f"Текст\n\n{SIG}"
    assert apply_signature("Текст", None) == "Текст"
    assert apply_signature("", SIG) == SIG
    assert apply_signature("Текст", "   ") == "Текст"


async def test_create_applies_channel_signature(db_session) -> None:
    channel = Channel(
        telegram_id=-100999000001,
        username="sig_test",
        title="Тест подписи",
        channel_type="channel",
        signature=SIG,
    )
    db_session.add(channel)
    await db_session.flush()

    service = PostService(db_session)
    _, version = await service.create(
        channel_id=channel.id,
        title="Тестовый пост",
        content="Проверка подписи.",
    )
    assert version.content == f"Проверка подписи.\n\n{SIG}"


async def test_update_content_does_not_duplicate_signature(db_session) -> None:
    channel = Channel(
        telegram_id=-100999000002,
        username="sig_test2",
        title="Тест подписи 2",
        channel_type="channel",
        signature=SIG,
    )
    db_session.add(channel)
    await db_session.flush()

    service = PostService(db_session)
    post, version = await service.create(
        channel_id=channel.id, title="Черновик", content="Текст без подписи."
    )
    assert version.content.endswith(SIG)

    _, updated = await service.update_content(post.id, content=version.content)
    assert updated.content == version.content


edit_marker = None
