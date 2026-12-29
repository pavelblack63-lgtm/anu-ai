"""Розыгрыш от предложения до получения приза. Telegram и AI без сети."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import func, select

from app.adapters.errors import AdapterResponseError, AdapterUnavailable
from app.adapters.llm.base import LLMAdapter, LLMChatResult
from app.adapters.telegram.http_bot import HttpTelegramBot
from app.adapters.telegram.http_publisher import HttpTelegramPublisher
from app.agents.orchestrator import AIResult, Orchestrator
from app.api.routes.giveaways import get_participant_bot
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import get_session_factory
from app.domain.models import Channel, Giveaway, GiveawayEntry, Post
from app.main import app
from app.schemas.giveaways import LaunchRequest
from app.scripts.giveaway_bot import handle_update
from app.services.ai_runtime import prompts_dir
from app.services.auth import create_owner, create_user
from app.services.giveaway_ideas import TEMPLATES, generate_week
from app.services.giveaways import draw, enter, launch, participant_bot
from app.services.posts import PostService, PublishBlocked
from app.services.publishing import PublishingService
from app.workers.tasks import _weekly_giveaways

CHAT = -1001224099327


def headers(user):
    settings = get_settings()
    token, _ = create_access_token(
        user.id, secret=settings.jwt_secret, algorithm=settings.jwt_algorithm, expires_minutes=15
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def campaign(db_session, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "telegram_publish_channel", "@manustylist")
    monkeypatch.setattr(cfg, "auto_schedule_enabled", False)
    channel = Channel(telegram_id=1224099327, title="MANU", username="manustylist")
    db_session.add(channel)
    owner = await create_owner(db_session, email="owner@example.com", password="secret123")
    await db_session.commit()
    bot = AsyncMock(spec=HttpTelegramBot)
    bot.get_me.return_value = {"id": 555, "username": "manu_gifts_bot"}
    bot.get_chat.return_value = {"type": "channel", "id": CHAT, "username": "manustylist"}
    bot.get_chat_member.side_effect = lambda chat, uid: {
        "status": "administrator" if uid == 555 else "member"
    }
    return channel, owner, bot


def form():
    return LaunchRequest(
        **TEMPLATES[0], contact="@organizer", closes_at=datetime.now(UTC) + timedelta(days=2)
    )


async def prepared(session, campaign):
    channel, owner, bot = campaign
    g = await generate_week(session, channel.id, None)
    await launch(session, bot, g.id, owner.id, form())
    await session.commit()
    return g


async def active(session, campaign):
    g = await prepared(session, campaign)
    post = await session.get(Post, g.announcement_id)
    post.status = "PUBLISHED"
    await session.commit()
    return g


async def test_generate_and_weekly_retry(db_session, campaign, monkeypatch):
    channel, _, _ = campaign
    runner = AsyncMock()
    runner.run.return_value = AIResult(
        "hermes", "text_generation", "post_writer", "", data={"variants": TEMPLATES}
    )
    monkeypatch.setattr(
        "app.services.ai_runtime.build_orchestrator", AsyncMock(return_value=runner)
    )
    monkeypatch.setattr(get_settings(), "giveaway_weekly_channel_id", channel.id)
    assert (await _weekly_giveaways())["status"] == "created"
    assert (await _weekly_giveaways())["status"] == "exists"
    assert runner.run.await_count == 1
    batch = await generate_week(db_session, channel.id, None)
    assert batch.source == "hermes" and len(batch.variants) == 3
    assert not batch.announcement_id
    assert not await db_session.scalar(select(Post.id))


@pytest.mark.parametrize(
    "variants",
    [
        [],
        TEMPLATES[:2],
        [TEMPLATES[0]] * 3,
        [*TEMPLATES[:2], {**TEMPLATES[2], "prize": "https://example.org"}],
    ],
)
async def test_bad_ai_does_not_consume_week(db_session, campaign, variants):
    channel, _, _ = campaign
    runner = AsyncMock()
    runner.run.return_value = AIResult(
        "llm", "text_generation", "post_writer", "", data={"variants": variants}
    )
    with pytest.raises(AdapterResponseError):
        await generate_week(db_session, channel.id, runner)
    await db_session.rollback()
    assert await db_session.scalar(select(Giveaway.id)) is None


async def test_full_flow_approval_button_subscription_and_secret(db_session, campaign):
    _, owner, bot = campaign
    g = await prepared(db_session, campaign)
    posts = PostService(db_session)
    assert (await posts.get(g.announcement_id)).status == "IN_REVIEW"
    assert "не открыт" in (await enter(db_session, bot, g.id, 101))[0]
    calls = []

    def transport(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": len(calls)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        publisher = HttpTelegramPublisher("fake-token", client=client)
        pub = PublishingService(db_session, publisher, None, "@manustylist")
        with pytest.raises(PublishBlocked):
            await pub.publish(g.announcement_id)
        await posts.approve(g.announcement_id, owner)
        with pytest.raises(PublishBlocked, match="Канал"):
            await PublishingService(db_session, publisher, None, "@other").publish(
                g.announcement_id
            )
        await pub.publish(g.announcement_id)
        button = calls[0]["reply_markup"]["inline_keyboard"][0][0]
        assert calls[0]["chat_id"] == CHAT
        assert button == {
            "text": "Участвовать",
            "url": f"https://t.me/manu_gifts_bot?start=g_{g.id.hex}",
        }
        first, _ = await enter(db_session, bot, g.id, 101)
        assert first == (await enter(db_session, bot, g.id, 101))[0]
        await enter(db_session, bot, g.id, 102)
        assert await db_session.scalar(select(func.count(GiveawayEntry.id))) == 2
        with pytest.raises(ValueError, match="ещё идёт"):
            await draw(db_session, bot, g.id, owner.id)
        g.closes_at = datetime.now(UTC) - timedelta(minutes=5)
        await db_session.commit()
        assert "завершён" in (await enter(db_session, bot, g.id, 103))[0]
        bot.get_chat_member.side_effect = lambda chat, uid: {
            "status": {555: "administrator", 101: "left", 102: "member"}[uid]
        }
        result = await draw(db_session, bot, g.id, owner.id)
        await db_session.commit()
        assert result == await draw(db_session, bot, g.id, owner.id)
        assert (await posts.get(result)).status == "IN_REVIEW"
        assert g.winner_ticket == await db_session.scalar(
            select(GiveawayEntry.ticket).where(GiveawayEntry.telegram_id == 102)
        )
        assert g.claim_code not in (await enter(db_session, bot, g.id, 102))[0]
        assert len(calls) == 1
        await posts.approve(result, owner)
        await pub.publish(result)
        assert g.winner_ticket in calls[-1]["text"]
        assert g.claim_code not in str(calls)
        assert g.claim_code in (await enter(db_session, bot, g.id, 102))[0]
        assert g.claim_code not in (await enter(db_session, bot, g.id, 101))[0]


async def test_duplicate_parallel_entries_and_draws(db_session, campaign):
    _, owner, bot = campaign
    g = await active(db_session, campaign)

    async def join_once():
        async with get_session_factory()() as session:
            answer = await enter(session, bot, g.id, 42)
            await session.commit()
            return answer

    a, b = await asyncio.gather(join_once(), join_once())
    assert a == b
    assert await db_session.scalar(select(func.count(GiveawayEntry.id))) == 1
    g.closes_at = datetime.now(UTC) - timedelta(minutes=5)
    await db_session.commit()

    async def draw_once():
        async with get_session_factory()() as session:
            result = await draw(session, bot, g.id, owner.id)
            await session.commit()
            return result

    first, second = await asyncio.gather(draw_once(), draw_once())
    assert first == second
    assert await db_session.scalar(select(func.count(Post.id))) == 2


async def test_empty_draw(db_session, campaign):
    _, owner, bot = campaign
    g = await active(db_session, campaign)
    g.closes_at = datetime.now(UTC) - timedelta(minutes=5)
    await db_session.commit()
    result = await draw(db_session, bot, g.id, owner.id)
    assert "Приз не разыгран" in (await PostService(db_session).current_version(result)).content
    assert not g.winner_ticket and not g.claim_code


async def test_no_silent_skip_on_telegram_error(db_session, campaign):
    _, owner, bot = campaign
    g = await active(db_session, campaign)
    await enter(db_session, bot, g.id, 100)
    g.closes_at = datetime.now(UTC) - timedelta(minutes=5)
    await db_session.commit()
    bot.get_chat_member.side_effect = [{"status": "administrator"}, {"status": "unknown"}]
    with pytest.raises(AdapterResponseError):
        await draw(db_session, bot, g.id, owner.id)
    assert g.result_id is None and g.drawn_at is None


async def test_private_start_and_retry(db_session, campaign):
    _, _, bot = campaign
    g = await active(db_session, campaign)
    sender = {"id": 42, "is_bot": False}
    message = {
        "chat": {"type": "private", "id": 42},
        "from": sender,
        "text": f"/start g_{g.id.hex}",
    }
    for other in ({"type": "channel", "id": CHAT}, {"type": "private", "id": 77}):
        await handle_update(db_session, bot, {"message": {**message, "chat": other}})
    bot.send_message.assert_not_called()
    bot.get_chat_member.side_effect = [{"status": "left"}, {"status": "member"}]
    await handle_update(db_session, bot, {"message": message})
    assert not await db_session.scalar(select(GiveawayEntry.id))
    keyboard = bot.send_message.call_args.kwargs["reply_markup"]["inline_keyboard"]
    assert keyboard[0][0]["url"] == "https://t.me/manustylist"
    update = {
        "callback_query": {
            "id": "q",
            "message": message,
            "from": sender,
            "data": keyboard[1][0]["callback_data"],
        }
    }
    await handle_update(db_session, bot, update)
    bot.answer_callback_query.assert_awaited_once_with("q")
    assert await db_session.scalar(select(GiveawayEntry.telegram_id)) == 42


async def test_tampering_and_edits(db_session, campaign):
    _, owner, _ = campaign
    g = await prepared(db_session, campaign)
    posts = PostService(db_session)
    await posts.approve(g.announcement_id, owner)
    version = await posts.current_version(g.announcement_id)
    original = version.giveaway
    version.giveaway = {**original, "url": "https://example.org"}
    with pytest.raises(PublishBlocked, match="content_hash"):
        await posts.assert_publishable(g.announcement_id)
    version.giveaway = original
    post, edited = await posts.update_content(g.announcement_id, content="Другие условия")
    assert post.status == "DRAFT" and edited.giveaway == original
    assert not await posts.active_approval(g.announcement_id)
    await posts.submit(post.id)
    with pytest.raises(PublishBlocked, match="условия"):
        await posts.approve(post.id, owner)


async def test_admin_guard_channel_and_deadline(db_session, campaign, monkeypatch):
    channel, owner, bot = campaign
    monkeypatch.setattr(get_settings(), "giveaway_bot_token", "")
    with pytest.raises(AdapterUnavailable):
        await participant_bot(db_session)
    g = await generate_week(db_session, channel.id, None)
    expired = form()
    expired.closes_at = datetime.now(UTC) - timedelta(minutes=1)
    with pytest.raises(ValueError, match="будущую"):
        await launch(db_session, bot, g.id, owner.id, expired)
    bot.get_chat_member.side_effect = None
    bot.get_chat_member.return_value = {"status": "member"}
    with pytest.raises(ValueError, match="администраторы"):
        await launch(db_session, bot, g.id, owner.id, form())
    bot.get_chat.return_value["id"] = -1009999999999
    with pytest.raises(ValueError, match="отличается"):
        await launch(db_session, bot, g.id, owner.id, form())


async def test_api_only_owner(db_session, api_client, campaign):
    channel, owner, bot = campaign
    editor = await create_user(
        db_session,
        email="editor@example.com",
        display_name="Редактор",
        password="secret123",
        role_codes=["EDITOR"],
    )
    await db_session.commit()
    url = "/api/v1/giveaways"
    query = {"channel_id": str(channel.id)}
    assert (await api_client.get(url, params=query)).status_code == 401
    assert (await api_client.get(url, params=query, headers=headers(editor))).status_code == 403
    auth = headers(owner)
    resp = await api_client.post(
        url + "/generate", json={**query, "source": "templates"}, headers=auth
    )
    assert resp.status_code == 200
    launch_url = f"{url}/{resp.json()['id']}/launch"
    app.dependency_overrides[get_participant_bot] = lambda: bot
    try:
        body = form().model_dump(mode="json")
        assert (
            await api_client.post(launch_url, json=body, headers=headers(editor))
        ).status_code == 403
        assert (await api_client.post(launch_url, json=body, headers=auth)).status_code == 200
        data = (await api_client.get(url, params=query, headers=auth)).json()
        assert data["items"][0]["announcement_status"] == "IN_REVIEW"
        assert len(data["items"][0]["variants"]) == 3
    finally:
        app.dependency_overrides.pop(get_participant_bot)


async def test_restore_cancelled_results_never_redraws(db_session, campaign):
    _, owner, bot = campaign
    g = await active(db_session, campaign)
    await enter(db_session, bot, g.id, 1000)
    g.closes_at = datetime.now(UTC) - timedelta(minutes=5)
    await db_session.commit()
    first = await draw(db_session, bot, g.id, owner.id)
    snapshot = g.winner_ticket, g.claim_code, g.drawn_at
    await PostService(db_session).cancel(first)
    await db_session.commit()
    bot.reset_mock()
    second = await draw(db_session, bot, g.id, owner.id)
    assert first != second and snapshot == (g.winner_ticket, g.claim_code, g.drawn_at)
    bot.get_chat_member.assert_not_called()


async def test_delayed_announcement_or_album_blocked(db_session, campaign):
    _, owner, _ = campaign
    g = await prepared(db_session, campaign)
    posts = PostService(db_session)
    await posts.set_schedule(g.announcement_id, g.closes_at)
    with pytest.raises(PublishBlocked, match="до завершения"):
        await posts.approve(g.announcement_id, owner)
    await posts.update_content(g.announcement_id, media_ids=["a", "b"])
    await posts.submit(g.announcement_id)
    with pytest.raises(PublishBlocked, match="одного фото"):
        await posts.approve(g.announcement_id, owner)


async def test_photo_button_and_get_member_transport(tmp_path):
    calls = []

    def transport(request):
        calls.append(request)
        return httpx.Response(
            200, json={"ok": True, "result": {"message_id": 42, "status": "member"}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        bot = HttpTelegramBot("test", client=client)
        assert (await bot.get_chat_member(CHAT, 123))["status"] == "member"
        assert calls[0].url.path.endswith("/getChatMember")
        assert json.loads(calls[0].content) == {"chat_id": CHAT, "user_id": 123}
        photo = tmp_path / "photo.jpg"
        photo.write_bytes(b"photo")
        publisher = HttpTelegramPublisher("test", client=client)
        await publisher.publish_post(
            channel=CHAT,
            text="Пост",
            entities=None,
            media_paths=[photo],
            reply_markup={
                "inline_keyboard": [[{"text": "Участвовать", "url": "https://t.me/test"}]]
            },
        )
        assert b'name="reply_markup"' in calls[1].content
        assert b"https://t.me/test" in calls[1].content


async def test_real_orchestrator_uses_giveaway_schema(db_session, campaign):
    channel, _, _ = campaign
    llm = AsyncMock(spec=LLMAdapter)
    llm.chat.return_value = LLMChatResult(json.dumps({"variants": TEMPLATES}), "test-model")
    runner = Orchestrator(hermes=None, llm=llm, prompts_dir=prompts_dir())
    batch = await generate_week(db_session, channel.id, runner)
    system, user = llm.chat.call_args.args[0]
    assert "giveaway_proposals" in system["content"]
    assert '"format": "giveaway_proposals"' in user["content"]
    assert '"minItems": 3' in user["content"]
    assert llm.chat.call_args.kwargs["response_format"] == "json"
    assert batch.source == "llm" and batch.variants == TEMPLATES


async def test_secondary_channel_cannot_generate_or_run_schedule(
    db_session, api_client, campaign, monkeypatch
):
    _, owner, _ = campaign
    other = Channel(telegram_id=-1001271965874, title="Работа")
    db_session.add(other)
    await db_session.commit()
    query = {"channel_id": str(other.id)}
    url = "/api/v1/giveaways"
    resp = await api_client.get(url, params=query, headers=headers(owner))
    assert resp.status_code == 404
    resp = await api_client.post(
        url + "/generate", json={**query, "source": "templates"}, headers=headers(owner)
    )
    assert resp.status_code == 404
    build_runner = AsyncMock()
    monkeypatch.setattr("app.services.ai_runtime.build_orchestrator", build_runner)
    monkeypatch.setattr(get_settings(), "giveaway_weekly_channel_id", other.id)
    assert (await _weekly_giveaways())["status"] == "invalid_channel"
    build_runner.assert_not_awaited()
    assert not await db_session.scalar(select(Giveaway.id))


async def test_old_channel_giveaway_frozen_after_channel_change(db_session, campaign, monkeypatch):
    _, owner, bot = campaign
    batch = await prepared(db_session, campaign)
    posts = PostService(db_session)
    bot.reset_mock()
    monkeypatch.setattr(get_settings(), "telegram_channel_id", 999999999)
    with pytest.raises(PublishBlocked, match="основного канала"):
        await posts.approve(batch.announcement_id, owner)
    with pytest.raises(ValueError, match="не найден"):
        await launch(db_session, bot, batch.id, owner.id, form())
    post = await db_session.get(Post, batch.announcement_id)
    post.status = "PUBLISHED"
    await db_session.commit()
    reply, link = await enter(db_session, bot, batch.id, 1000)
    assert "не открыт" in reply and link is None
    assert not await db_session.scalar(select(GiveawayEntry.id))
    batch.closes_at = datetime.now(UTC) - timedelta(minutes=5)
    await db_session.commit()
    with pytest.raises(ValueError, match="не найден"):
        await draw(db_session, bot, batch.id, owner.id)
    bot.get_chat_member.assert_not_called()
    assert not batch.result_id
