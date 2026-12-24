"""Тесты Telegram Approval Bot: уведомления, callback, безопасность."""

from __future__ import annotations

import pytest
from sqlalchemy import select

import app.api.routes.telegram_bot as telegram_routes
from app.adapters.errors import AdapterResponseError, AdapterUncertain
from app.api.deps import get_telegram_bot_adapter
from app.core.config import Settings, get_settings
from app.core.security import create_access_token
from app.domain.models import (
    Approval,
    AuditLog,
    Channel,
    Post,
    User,
)
from app.main import app
from app.services.approval_bot import (
    ApprovalBotService,
    BotNotConfigured,
)
from app.services.auth import create_owner, create_user
from app.services.posts import PostService


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.answers: list[dict] = []
        self.photos: list[dict] = []
        self.albums: list[dict] = []
        self.caption_edits: list[dict] = []
        self.fail_photo = False
        self.photo_messages: set[int] = set()
        self.me = {"id": 42, "username": "manu_bot", "first_name": "MANU"}

    async def get_me(self):
        return self.me

    async def send_message(self, chat_id, text, *, reply_markup=None):
        self.sent.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return {"message_id": 500 + len(self.sent)}

    async def send_photo(
        self, chat_id, photo_path, *, caption=None, parse_mode="HTML", reply_markup=None
    ):
        if self.fail_photo:
            raise AdapterResponseError("фото: сбой")
        self.photos.append(
            {
                "chat_id": chat_id,
                "path": str(photo_path),
                "caption": caption,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            }
        )
        message_id = 600 + len(self.photos)
        self.photo_messages.add(message_id)
        return {"message_id": message_id}

    async def send_media_group(self, chat_id, paths, *, caption=None, parse_mode="HTML"):
        if self.fail_photo:
            raise AdapterResponseError("альбом: сбой")
        self.albums.append(
            {
                "chat_id": chat_id,
                "paths": [str(path) for path in paths],
                "caption": caption,
                "parse_mode": parse_mode,
            }
        )
        return [{"message_id": 700 + index} for index in range(len(paths))]

    async def edit_message_text(self, chat_id, message_id, text, *, reply_markup=None):
        if message_id in self.photo_messages:
            # как настоящий Bot API: у фото-сообщения нет text
            raise AdapterResponseError("Telegram Bot API editMessageText: HTTP 400")
        self.edits.append(
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "reply_markup": reply_markup,
            }
        )
        return {"message_id": message_id}

    async def edit_message_caption(
        self, chat_id, message_id, *, caption=None, parse_mode="HTML", reply_markup=None
    ):
        self.caption_edits.append(
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "caption": caption,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            }
        )
        return {"message_id": message_id}

    async def answer_callback_query(self, callback_query_id, *, text=None, show_alert=False):
        self.answers.append({"id": callback_query_id, "text": text})

    async def set_webhook(self, url, *, secret_token=None):
        return True

    async def delete_webhook(self):
        return True

    async def aclose(self):
        return None


@pytest.fixture(autouse=True)
def configured_publish_target(monkeypatch):
    monkeypatch.setattr(get_settings(), "telegram_publish_channel", "@test")


async def _channel(session) -> Channel:
    channel = Channel(telegram_id=1224099327, title="MANU", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    return channel


async def _owner(session, telegram_id: int = 555) -> User:
    owner = await create_owner(session, email="owner@example.com", password="secret123")
    owner.telegram_user_id = telegram_id
    await session.flush()
    return owner


async def _post_in_review(session, channel_id) -> Post:
    service = PostService(session)
    post, _ = await service.create(
        channel_id=channel_id, title="Капсула", content="Текст публикации"
    )
    await service.submit(post.id)
    await session.flush()
    return post


def _token_from_bot(bot: FakeBot, index: int = 0) -> str:
    keyboard = bot.sent[index]["reply_markup"]["inline_keyboard"]
    data = keyboard[0][0]["callback_data"]
    return data.split(":", 1)[1]


def _callback(token: str, from_id: int, callback_id: str = "cb-1") -> dict:
    return {
        "update_id": 1,
        "callback_query": {
            "id": callback_id,
            "from": {"id": from_id},
            "data": f"approve:{token}",
        },
    }


# =====================================================================
# Сервис: уведомления
# =====================================================================


async def test_notify_requires_bot(db_session) -> None:
    channel = await _channel(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = ApprovalBotService(db_session, None)
    with pytest.raises(BotNotConfigured):
        await service.notify_post(post.id, chat_id=555, dashboard_url="http://localhost:5173")


async def test_notify_sends_keyboard_and_persists(db_session) -> None:
    channel = await _channel(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)

    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )

    assert notification.status == "pending"
    assert notification.message_id == 501
    assert len(notification.callback_token) >= 32
    assert "Капсула" in bot.sent[0]["text"]
    assert "Адресат: @test" in bot.sent[0]["text"]
    assert notification.telegram_target == "@test"
    keyboard = bot.sent[0]["reply_markup"]["inline_keyboard"]
    assert keyboard[0][0]["callback_data"].startswith("approve:")
    assert keyboard[1][1]["url"] == "http://localhost:5173"


# =====================================================================
# Сервис: фото к карточке согласования
# =====================================================================


async def test_notify_sends_photo_with_caption_and_keyboard(
    db_session, tmp_path, monkeypatch
) -> None:
    from app.core.config import get_settings
    from app.domain.models import MediaAsset

    monkeypatch.setattr(get_settings(), "media_root", str(tmp_path))
    pics = tmp_path / "pics"
    pics.mkdir()
    (pics / "x.jpg").write_bytes(b"\xff\xd8\xff\xe0jpeg")

    channel = await _channel(db_session)
    media = MediaAsset(
        channel_id=channel.id,
        identity="generated:test",
        kind="generated_image",
        source_type="generated",
        status="copied",
        local_path="pics/x.jpg",
        rights_status="owned",
    )
    db_session.add(media)
    await db_session.flush()

    service_posts = PostService(db_session)
    post, _ = await service_posts.create(
        channel_id=channel.id,
        title="Пост с фото",
        content="Текст поста",
        media_ids=[str(media.id)],
    )
    await service_posts.submit(post.id)

    bot = FakeBot()
    await ApprovalBotService(db_session, bot).notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )

    # Пост и фото идут ОДНИМ сообщением: фото с подписью и кнопками
    assert len(bot.photos) == 1
    assert bot.photos[0]["chat_id"] == 555
    assert bot.photos[0]["path"].endswith("x.jpg")
    assert "Текст поста" in bot.photos[0]["caption"]
    assert "Публикация на согласование" in bot.photos[0]["caption"]
    assert bot.photos[0]["parse_mode"] == "HTML"
    keyboard = bot.photos[0]["reply_markup"]["inline_keyboard"]
    assert keyboard[0][0]["callback_data"].startswith("approve:")
    # отдельного текстового сообщения нет
    assert bot.sent == []


async def test_notify_caption_fits_telegram_limit(db_session, tmp_path, monkeypatch) -> None:
    from app.core.config import get_settings
    from app.domain.models import MediaAsset

    monkeypatch.setattr(get_settings(), "media_root", str(tmp_path))
    pics = tmp_path / "pics"
    pics.mkdir()
    (pics / "x.jpg").write_bytes(b"\xff\xd8\xff\xe0jpeg")

    channel = await _channel(db_session)
    media = MediaAsset(
        channel_id=channel.id,
        identity="generated:long",
        kind="generated_image",
        source_type="generated",
        status="copied",
        local_path="pics/x.jpg",
        rights_status="owned",
    )
    db_session.add(media)
    await db_session.flush()
    service_posts = PostService(db_session)
    post, _ = await service_posts.create(
        channel_id=channel.id,
        title="Длинный пост",
        content="Слово " * 400,
        media_ids=[str(media.id)],
    )
    await service_posts.submit(post.id)
    bot = FakeBot()
    await ApprovalBotService(db_session, bot).notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    assert len(bot.photos) == 1
    assert len(bot.photos[0]["caption"]) <= 1024
    assert "текст сокращён" in bot.photos[0]["caption"]
    # обрезанный HTML снимается до текста: тегов в подписи нет
    assert "<b>" not in bot.photos[0]["caption"]
    assert bot.photos[0]["parse_mode"] is None


async def test_notify_album_for_two_photos(db_session, tmp_path, monkeypatch) -> None:
    from app.core.config import get_settings
    from app.domain.models import MediaAsset

    monkeypatch.setattr(get_settings(), "media_root", str(tmp_path))
    pics = tmp_path / "pics"
    pics.mkdir()
    ids: list[str] = []
    channel = await _channel(db_session)
    for index in range(2):
        (pics / f"p{index}.jpg").write_bytes(b"\xff\xd8\xff\xe0jpeg")
        media = MediaAsset(
            channel_id=channel.id,
            identity=f"generated:album:{index}",
            kind="generated_image",
            source_type="generated",
            status="copied",
            local_path=f"pics/p{index}.jpg",
            rights_status="owned",
        )
        db_session.add(media)
        await db_session.flush()
        ids.append(str(media.id))
    service_posts = PostService(db_session)
    post, _ = await service_posts.create(
        channel_id=channel.id, title="Альбом", content="Текст альбома", media_ids=ids
    )
    await service_posts.submit(post.id)
    bot = FakeBot()
    await ApprovalBotService(db_session, bot).notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    assert len(bot.albums) == 1
    assert len(bot.albums[0]["paths"]) == 2
    assert "Текст альбома" in bot.albums[0]["caption"]
    assert bot.photos == []
    # кнопки под альбомом — отдельным сообщением-носителем
    assert len(bot.sent) == 1
    assert bot.sent[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].startswith(
        "approve:"
    )


async def test_notify_falls_back_to_text_when_photo_fails(
    db_session, tmp_path, monkeypatch
) -> None:
    from app.core.config import get_settings
    from app.domain.models import MediaAsset

    monkeypatch.setattr(get_settings(), "media_root", str(tmp_path))
    pics = tmp_path / "pics"
    pics.mkdir()
    (pics / "x.jpg").write_bytes(b"\xff\xd8\xff\xe0jpeg")
    channel = await _channel(db_session)
    media = MediaAsset(
        channel_id=channel.id,
        identity="generated:fallback",
        kind="generated_image",
        source_type="generated",
        status="copied",
        local_path="pics/x.jpg",
        rights_status="owned",
    )
    db_session.add(media)
    await db_session.flush()
    service_posts = PostService(db_session)
    post, _ = await service_posts.create(
        channel_id=channel.id,
        title="Сбой фото",
        content="Текст поста",
        media_ids=[str(media.id)],
    )
    await service_posts.submit(post.id)
    bot = FakeBot()
    bot.fail_photo = True
    notification = await ApprovalBotService(db_session, bot).notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    assert notification.status == "pending"
    assert len(bot.sent) == 1
    assert "Текст поста" in bot.sent[0]["text"]
    assert bot.sent[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].startswith(
        "approve:"
    )


async def test_media_without_rights_not_sent_to_chat(db_session, tmp_path, monkeypatch) -> None:
    from app.core.config import get_settings
    from app.domain.models import MediaAsset

    monkeypatch.setattr(get_settings(), "media_root", str(tmp_path))
    pics = tmp_path / "pics"
    pics.mkdir()
    (pics / "x.jpg").write_bytes(b"\xff\xd8\xff\xe0jpeg")
    channel = await _channel(db_session)
    media = MediaAsset(
        channel_id=channel.id,
        identity="generated:unclear",
        kind="generated_image",
        source_type="generated",
        status="copied",
        local_path="pics/x.jpg",
        rights_status="unclear",
    )
    db_session.add(media)
    await db_session.flush()
    service_posts = PostService(db_session)
    post, _ = await service_posts.create(
        channel_id=channel.id, title="Без прав", content="Текст", media_ids=[str(media.id)]
    )
    await service_posts.submit(post.id)
    bot = FakeBot()
    await ApprovalBotService(db_session, bot).notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    assert bot.photos == []
    assert bot.albums == []
    assert len(bot.sent) == 1


async def test_notify_without_media_does_not_send_photo(db_session) -> None:
    channel = await _channel(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    await ApprovalBotService(db_session, bot).notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    assert bot.photos == []
    assert "Фото:" not in bot.sent[0]["text"]


async def test_notify_requires_in_review(db_session) -> None:
    channel = await _channel(db_session)
    service = PostService(db_session)
    post, _ = await service.create(channel_id=channel.id, title="Т", content="Т")
    bot = FakeBot()
    with pytest.raises(Exception, match="IN_REVIEW"):
        await ApprovalBotService(db_session, bot).notify_post(
            post.id, chat_id=555, dashboard_url="http://localhost:5173"
        )


# =====================================================================
# Сервис: callback
# =====================================================================


async def test_callback_does_not_confirm_changed_target(db_session, monkeypatch) -> None:
    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    assert notification.telegram_target == "@test"
    monkeypatch.setattr(get_settings(), "telegram_publish_channel", "@changed")

    result = await service.handle_update(
        _callback(notification.callback_token, from_id=555), owner_telegram_id=555
    )
    assert not result["handled"]
    assert notification.status == "expired"
    assert post.status == "IN_REVIEW"
    assert await PostService(db_session).active_approval(post.id) is None
    assert "Адресат Telegram изменился" in bot.edits[-1]["text"]


async def test_callback_rejects_legacy_card_without_target(db_session) -> None:
    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    notification.telegram_target = None
    await db_session.flush()

    result = await service.handle_update(
        _callback(notification.callback_token, from_id=555), owner_telegram_id=555
    )
    assert not result["handled"]
    assert result["reason"] == "missing_target"
    assert notification.status == "expired"
    assert post.status == "IN_REVIEW"
    assert await PostService(db_session).active_approval(post.id) is None


async def test_callback_approve_by_owner(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )

    result = await service.handle_update(
        _callback(notification.callback_token, from_id=555),
        owner_telegram_id=555,
    )
    await db_session.flush()

    assert result["handled"] is True
    assert result["action"] == "approve"
    # Пост без времени получает автослот и сразу уходит в SCHEDULED
    assert post.status == "SCHEDULED"
    assert post.scheduled_at is not None
    approval = await db_session.scalar(
        select(Approval).where(Approval.post_id == post.id, Approval.status == "active")
    )
    assert approval is not None
    assert notification.status == "approved"
    assert notification.responded_by_user_id == owner.id
    assert bot.answers and "одобрена" in bot.answers[-1]["text"]
    assert bot.edits and "одобрена" in bot.edits[-1]["text"]

    audit = await db_session.scalar(select(AuditLog).where(AuditLog.action == "telegram_approve"))
    assert audit is not None
    auto_audit = await db_session.scalar(
        select(AuditLog).where(AuditLog.action == "post_auto_scheduled")
    )
    assert auto_audit is not None
    assert auto_audit.detail["scheduled_at"] == post.scheduled_at.isoformat()
    assert audit.entity_id == str(post.id)


async def test_callback_on_photo_card_edits_caption(db_session, tmp_path, monkeypatch) -> None:
    from app.core.config import get_settings
    from app.domain.models import MediaAsset

    monkeypatch.setattr(get_settings(), "media_root", str(tmp_path))
    pics = tmp_path / "pics"
    pics.mkdir()
    (pics / "x.jpg").write_bytes(b"\xff\xd8\xff\xe0jpeg")
    channel = await _channel(db_session)
    await _owner(db_session)
    media = MediaAsset(
        channel_id=channel.id,
        identity="generated:cbphoto",
        kind="generated_image",
        source_type="generated",
        status="copied",
        local_path="pics/x.jpg",
        rights_status="owned",
    )
    db_session.add(media)
    await db_session.flush()
    service_posts = PostService(db_session)
    post, _ = await service_posts.create(
        channel_id=channel.id,
        title="Фото-карточка",
        content="Текст поста",
        media_ids=[str(media.id)],
    )
    await service_posts.submit(post.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    assert notification.message_id in bot.photo_messages

    result = await service.handle_update(
        _callback(notification.callback_token, from_id=555), owner_telegram_id=555
    )
    await db_session.flush()
    assert result["handled"] is True
    # editMessageText по фото не проходит → правится caption
    assert bot.edits == []
    assert len(bot.caption_edits) == 1
    assert "одобрена" in bot.caption_edits[0]["caption"]
    assert bot.caption_edits[0]["reply_markup"] == {"inline_keyboard": []}


async def test_callback_from_stranger_rejected(db_session) -> None:
    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )

    result = await service.handle_update(
        _callback(notification.callback_token, from_id=999),
        owner_telegram_id=555,
    )
    await db_session.flush()

    assert result["handled"] is False
    assert result["reason"] == "not_owner"
    assert post.status == "IN_REVIEW"
    assert notification.status == "pending"


async def test_callback_user_without_owner_role(db_session) -> None:
    channel = await _channel(db_session)
    user = await create_user(
        db_session,
        email="editor@example.com",
        display_name="Editor",
        password="secret123",
        role_codes=["EDITOR"],
    )
    user.telegram_user_id = 777
    await db_session.flush()
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=777, dashboard_url="http://localhost:5173"
    )

    result = await service.handle_update(
        _callback(notification.callback_token, from_id=777),
        owner_telegram_id=777,
    )
    await db_session.flush()

    assert result["handled"] is False
    assert result["reason"] == "not_owner_role"
    assert post.status == "IN_REVIEW"


async def test_callback_revise(db_session) -> None:
    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )

    update = _callback(notification.callback_token, from_id=555)
    update["callback_query"]["data"] = f"revise:{notification.callback_token}"
    result = await service.handle_update(update, owner_telegram_id=555)
    await db_session.flush()

    assert result["handled"] is True
    # «На доработку» — отдельный статус, а не отклонение
    assert post.status == "REVISION"
    assert post.revision_round == 1
    assert notification.status == "revised"
    assert "Что исправить" in bot.sent[-1]["text"]
    audit = await db_session.scalar(select(AuditLog).where(AuditLog.action == "telegram_revise"))
    assert audit is not None and audit.entity_id == str(post.id)


async def test_callback_stale_version_not_approved(db_session) -> None:
    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )

    posts = PostService(db_session)
    await posts.update_content(post.id, content="Изменённый текст")
    await db_session.flush()

    result = await service.handle_update(
        _callback(notification.callback_token, from_id=555),
        owner_telegram_id=555,
    )
    await db_session.flush()

    assert result["handled"] is False
    assert result["reason"] == "stale_version"
    assert notification.status == "expired"
    assert post.status == "DRAFT"


async def test_callback_sees_new_version_after_waiting_for_post_lock(
    db_session, monkeypatch
) -> None:
    import asyncio

    from app.db.session import get_session_factory

    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    notification = await ApprovalBotService(db_session, bot).notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    post_id, callback_token = post.id, notification.callback_token
    await db_session.commit()

    entered = asyncio.Event()
    real_lock = PostService.get_for_update
    async with get_session_factory()() as editor, get_session_factory()() as reviewer:
        # Keep v2 uncommitted until the callback has reached the state lock.
        posts = PostService(editor)
        await posts.update_content(post_id, content="Текст V2")
        await posts.submit(post_id)

        async def signal_lock(self, locked_post_id):
            if self.session is reviewer:
                entered.set()
            return await real_lock(self, locked_post_id)

        monkeypatch.setattr(PostService, "get_for_update", signal_lock)
        task = asyncio.create_task(ApprovalBotService(reviewer, bot).handle_update(
            _callback(callback_token, from_id=555), owner_telegram_id=555
        ))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            await editor.commit()
            result = await asyncio.wait_for(task, 5)
            await reviewer.commit()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    assert result["handled"] is False
    assert result["reason"] == "stale_version"
    await db_session.refresh(post)
    assert post.status == "IN_REVIEW"
    assert await PostService(db_session).active_approval(post_id) is None


async def test_review_transitions_reject_expected_old_version(db_session) -> None:
    from app.services.posts import PostStateError

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    posts = PostService(db_session)
    old = await posts.current_version(post.id)
    await posts.update_content(post.id, content="Текст V2")
    await posts.submit(post.id)

    for action in (posts.approve, posts.reject, posts.request_revision):
        with pytest.raises(PostStateError, match="Версия изменилась"):
            await action(post.id, owner, expected_version_id=old.id)
    assert post.status == "IN_REVIEW"
    assert await posts.active_approval(post.id) is None


async def test_callback_already_processed(db_session) -> None:
    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    await service.handle_update(
        _callback(notification.callback_token, from_id=555),
        owner_telegram_id=555,
    )
    result = await service.handle_update(
        _callback(notification.callback_token, from_id=555, callback_id="cb-2"),
        owner_telegram_id=555,
    )
    assert result["reason"] == "already_processed"


async def test_owner_id_required(db_session) -> None:
    channel = await _channel(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    with pytest.raises(BotNotConfigured):
        await service.handle_update(
            _callback(notification.callback_token, from_id=555),
            owner_telegram_id=None,
        )


# =====================================================================
# API
# =====================================================================


@pytest.fixture
def bot_overrides(monkeypatch):
    bot = FakeBot()
    real = get_settings()
    forced = Settings(
        environment="test",
        database_url=real.database_url,
        jwt_secret=real.jwt_secret,
        telegram_bot_token="test-bot-token",
        telegram_webhook_secret="webhook-secret",
        telegram_owner_user_id=555,
        telegram_dashboard_url="http://localhost:5173",
        telegram_webhook_url="https://example.test/api/v1/telegram/webhook",
        telegram_publish_channel="@test",
    )
    monkeypatch.setattr(telegram_routes, "get_settings", lambda: forced)
    # Настройки теперь разрешаются через app_settings (БД → .env)
    from app.services import app_settings as app_settings_service

    monkeypatch.setattr(app_settings_service, "get_settings", lambda: forced)
    app.dependency_overrides[get_telegram_bot_adapter] = lambda: bot
    previous = dict(app.dependency_overrides)
    yield bot
    app.dependency_overrides = {
        key: value for key, value in previous.items() if key is not get_telegram_bot_adapter
    }


def _owner_token(user: User) -> str:
    settings = get_settings()
    token, _ = create_access_token(
        user.id,
        secret=settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    return token


async def test_api_notify_and_webhook_approve(db_session, api_client, bot_overrides) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    await db_session.commit()

    token = _owner_token(owner)
    headers = {"Authorization": f"Bearer {token}"}

    resp = await api_client.post(f"/api/v1/telegram/notify/{post.id}", headers=headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "pending"
    assert "callback_token" not in body

    duplicate = await api_client.post(f"/api/v1/telegram/notify/{post.id}", headers=headers)
    assert duplicate.status_code == 201
    assert duplicate.json()["id"] == body["id"]
    assert len(bot_overrides.sent) == 1

    callback_token = _token_from_bot(bot_overrides)

    # Неверный секрет
    resp = await api_client.post(
        "/api/v1/telegram/webhook",
        json=_callback(callback_token, from_id=555),
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
    )
    assert resp.status_code == 403

    # Верный секрет → одобрение
    resp = await api_client.post(
        "/api/v1/telegram/webhook",
        json=_callback(callback_token, from_id=555),
        headers={"X-Telegram-Bot-Api-Secret-Token": "webhook-secret"},
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["handled"] is True
    assert result["action"] == "approve"

    post_id = post.id
    db_session.expire_all()
    stored = await db_session.scalar(select(Post).where(Post.id == post_id))
    assert stored is not None and stored.status == "SCHEDULED"


async def test_api_status_and_me(db_session, api_client, bot_overrides) -> None:
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, (await _channel(db_session)).id)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {_owner_token(owner)}"}
    resp = await api_client.get("/api/v1/telegram/status", headers=headers)
    assert resp.status_code == 200
    status = resp.json()
    assert status["configured"] is True
    assert status["owner_configured"] is True
    assert status["webhook_secret_configured"] is True

    resp = await api_client.get("/api/v1/telegram/me", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["username"] == "manu_bot"

    # notify для DRAFT → 409/400 (не IN_REVIEW)
    posts = PostService(db_session)
    draft, _ = await posts.create(channel_id=post.channel_id, title="Черновик", content="x")
    await db_session.commit()
    resp = await api_client.post(f"/api/v1/telegram/notify/{draft.id}", headers=headers)
    assert resp.status_code in (400, 409)


async def test_api_webhook_requires_secret_config(db_session, api_client, monkeypatch) -> None:
    real = get_settings()
    forced = Settings(
        environment="test",
        database_url=real.database_url,
        jwt_secret=real.jwt_secret,
        telegram_bot_token="token",
        telegram_webhook_secret="",
        telegram_owner_user_id=555,
    )
    monkeypatch.setattr(telegram_routes, "get_settings", lambda: forced)
    app.dependency_overrides[get_telegram_bot_adapter] = lambda: FakeBot()
    try:
        resp = await api_client.post("/api/v1/telegram/webhook", json={})
        assert resp.status_code == 503
    finally:
        app.dependency_overrides.pop(get_telegram_bot_adapter, None)


async def test_api_notify_without_bot_returns_503(db_session, api_client) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    await db_session.commit()

    token = _owner_token(owner)
    resp = await api_client.post(
        f"/api/v1/telegram/notify/{post.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 503


async def test_album_buttons_failure_is_uncertain_no_resend(db_session, tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from app.domain.models import PostVersion

    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    versions = PostVersion(media_ids=["test-id"])
    photo = tmp_path / "image.jpg"
    monkeypatch.setattr(service, "_resolve_media_paths", AsyncMock(return_value=[photo, photo]))
    monkeypatch.setattr(bot, "send_message", AsyncMock(side_effect=AdapterResponseError("400")))
    with pytest.raises(AdapterUncertain, match="Альбом отправлен"):
        await service._send_card(555, versions, "test", {})
    assert len(bot.albums) == 1
    assert bot.send_message.await_count == 1
