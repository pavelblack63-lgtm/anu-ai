"""Тесты полного цикла доработки публикаций.

IN_REVIEW --«На доработку»--> REVISION (открытый PostRevision + комментарий)
REVISION --правка/AI rework--> новая версия --> submit --> IN_REVIEW.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.adapters.errors import AdapterResponseError, AIUnavailable
from app.agents.orchestrator import AIResult
from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import AuditLog, Channel, PostRevision, RevisionReworkJob, User
from app.services.approval_bot import ApprovalBotService
from app.services.auth import create_owner, create_user
from app.services.posts import ApprovalPermissionError, PostService, PostStateError
from app.services.revisions import RevisionReworkService


class FakeRunner:
    """Дублёр Orchestrator/LLM: возвращает заданный JSON или ошибку."""

    def __init__(self, data: dict | None = None, error: Exception | None = None) -> None:
        self.data = data
        self.error = error
        self.calls: list[dict] = []

    async def run(
        self,
        task_type: str,
        payload: dict,
        context: dict | None = None,
        *,
        json_output: bool = False,
        timeout_seconds: int | None = None,
    ) -> AIResult:
        self.calls.append(
            {
                "task_type": task_type,
                "payload": payload,
                "context": context,
                "json_output": json_output,
            }
        )
        if self.error is not None:
            raise self.error
        data = dict(self.data or {})
        return AIResult(
            source="llm",
            task_type=task_type,
            role="post_writer",
            content=json.dumps(data, ensure_ascii=False),
            data=data,
            usage={"prompt_tokens": 10, "completion_tokens": 20},
        )


async def _channel(session, signature: str | None = None) -> Channel:
    channel = Channel(
        telegram_id=1224099327,
        title="MANU",
        channel_type="public_channel",
        signature=signature,
    )
    session.add(channel)
    await session.flush()
    return channel


async def _owner(session, telegram_id: int = 555) -> User:
    owner = await create_owner(session, email="owner@example.com", password="secret123")
    owner.telegram_user_id = telegram_id
    await session.flush()
    return owner


async def _user(session, email: str, roles: list[str], telegram_id: int = 777) -> User:
    user = await create_user(
        session,
        email=email,
        display_name=email,
        password="secret123",
        role_codes=roles,
    )
    user.telegram_user_id = telegram_id
    await session.flush()
    return user


async def _post_in_review(
    session, channel_id, title: str = "Капсула", content: str = "Текст публикации"
):
    service = PostService(session)
    post, _ = await service.create(channel_id=channel_id, title=title, content=content)
    await service.submit(post.id)
    await session.flush()
    return post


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
# Сервис: запрос доработки
# =====================================================================


async def test_request_revision_moves_to_revision_and_opens_request(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)

    updated = await service.request_revision(post.id, owner, "  Сделай короче  ")
    await db_session.flush()

    assert updated.status == "REVISION"
    assert updated.revision_comment == "Сделай короче"
    assert updated.revision_round == 1
    assert updated.revision_requested_by_id == owner.id
    assert updated.revision_requested_at is not None

    revision = await service.open_revision(post.id)
    assert revision is not None
    assert revision.status == "open"
    assert revision.comment == "Сделай короче"
    assert revision.requested_by_id == owner.id


async def test_request_revision_allowed_for_editor(db_session) -> None:
    channel = await _channel(db_session)
    editor = await _user(db_session, "editor@example.com", ["EDITOR"])
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)

    updated = await service.request_revision(post.id, editor, "Поправь пример")
    assert updated.status == "REVISION"


async def test_request_revision_forbidden_for_viewer(db_session) -> None:
    channel = await _channel(db_session)
    viewer = await _user(db_session, "viewer@example.com", ["VIEWER"])
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)

    with pytest.raises(ApprovalPermissionError):
        await service.request_revision(post.id, viewer, "Нельзя")
    assert post.status == "IN_REVIEW"


async def test_request_revision_requires_in_review(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    service = PostService(db_session)
    post, _ = await service.create(channel_id=channel.id, title="Т", content="Текст")

    with pytest.raises(PostStateError):
        await service.request_revision(post.id, owner, "Нельзя")


async def test_update_from_revision_keeps_status_and_submit_closes_request(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)
    await service.request_revision(post.id, owner, "Сделай короче")

    edited, version2 = await service.update_content(post.id, content="Коротко")
    await db_session.flush()
    # Пока редактор не отправил заново — публикация остаётся «на доработке»
    assert edited.status == "REVISION"
    assert version2.version_number == 2

    submitted = await service.submit(post.id)
    await db_session.flush()
    assert submitted.status == "IN_REVIEW"
    assert await service.open_revision(post.id) is None

    revision = await db_session.scalar(select(PostRevision).where(PostRevision.post_id == post.id))
    assert revision.status == "addressed"
    assert revision.addressed_version_id == version2.id
    assert revision.addressed_at is not None
    # Комментарий остаётся в истории публикации до следующего раунда
    assert post.revision_comment == "Сделай короче"


async def test_cancel_closes_open_revision(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)
    await service.request_revision(post.id, owner, "Перепиши")

    await service.cancel(post.id)
    await db_session.flush()

    revision = await db_session.scalar(select(PostRevision).where(PostRevision.post_id == post.id))
    assert revision.status == "cancelled"
    assert await service.open_revision(post.id) is None


async def test_second_revision_round_increments(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)

    await service.request_revision(post.id, owner, "Раунд 1")
    await service.update_content(post.id, content="Версия 2")
    await service.submit(post.id)
    await service.request_revision(post.id, owner, "Раунд 2")
    await db_session.flush()

    assert post.revision_round == 2
    assert post.revision_comment == "Раунд 2"
    revisions = await service.list_revisions(post.id)
    assert sorted(r.status for r in revisions) == ["addressed", "open"]


# =====================================================================
# Сервис: AI-доработка
# =====================================================================


async def test_ai_rework_creates_new_version_and_resubmits(db_session) -> None:
    channel = await _channel(db_session, signature="— Екатерина, @katproductolog")
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id, content="Слишком длинный текст")
    service = PostService(db_session)
    await service.request_revision(post.id, owner, "Сделай короче")

    runner = FakeRunner({"title": "Новый заголовок", "content": "Коротко и по делу"})
    new_post, version, meta = await RevisionReworkService(db_session, runner).rework(post.id, owner)
    await db_session.flush()

    assert new_post.status == "IN_REVIEW"
    assert version.version_number == 2
    assert version.title == "Новый заголовок"
    # Подпись канала добавляется платформой, а не моделью
    assert version.content == "Коротко и по делу\n\n— Екатерина, @katproductolog"
    assert version.telegram_entities == []
    assert meta["source"] == "llm"

    call = runner.calls[0]
    assert call["task_type"] == "text_generation"
    assert call["json_output"] is True
    assert call["payload"]["task"] == "rework"
    assert call["payload"]["feedback"] == "Сделай короче"
    assert call["payload"]["current_content"] == "Слишком длинный текст"

    revision = await db_session.scalar(select(PostRevision).where(PostRevision.post_id == post.id))
    assert revision.status == "addressed"
    assert revision.addressed_version_id == version.id

    audit = await db_session.scalar(select(AuditLog).where(AuditLog.action == "post_reworked_ai"))
    assert audit is not None
    assert audit.entity_id == str(post.id)


@pytest.mark.parametrize("change", ["edit", "cancel", "resubmit", "comment"])
async def test_ai_rework_does_not_apply_stale_result(db_session, change) -> None:
    from app.db.session import get_session_factory

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    post_id = post.id
    service = PostService(db_session)
    await service.request_revision(post_id, owner)
    await db_session.commit()

    class ConcurrentChangeRunner(FakeRunner):
        async def run(self, *args, **kwargs):
            async with get_session_factory()() as other:
                editor = PostService(other)
                if change == "edit":
                    await editor.update_content(post_id, content="Ручная правка")
                elif change == "cancel":
                    await editor.cancel(post_id)
                elif change == "resubmit":
                    await editor.submit(post_id)
                else:
                    await editor.add_revision_comment(post_id, "Новое замечание")
                await other.commit()
            return await super().run(*args, **kwargs)

    runner = ConcurrentChangeRunner({"content": "Устаревший AI-ответ"})
    with pytest.raises(PostStateError, match="устаревший результат"):
        await RevisionReworkService(db_session, runner).rework(post_id, owner)
    await db_session.rollback()

    version = await service.current_version(post_id)
    current = await service.get(post_id)
    assert version.content != "Устаревший AI-ответ"
    assert version.version_number == (2 if change == "edit" else 1)
    if change == "edit":
        assert version.content == "Ручная правка"
    elif change == "cancel":
        assert current.status == "CANCELLED"
    elif change == "resubmit":
        assert current.status == "IN_REVIEW"
    else:
        assert (await service.open_revision(post_id)).comment == "Новое замечание"


async def test_concurrent_rework_does_not_call_ai_twice(db_session) -> None:
    from app.db.session import get_session_factory

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    post_id = post.id
    await PostService(db_session).request_revision(post_id, owner)
    await db_session.commit()
    second_runner = FakeRunner({"content": "Лишний ответ"})

    class ConcurrentRunner(FakeRunner):
        async def run(self, *args, **kwargs):
            async with get_session_factory()() as other:
                with pytest.raises(PostStateError, match="уже выполняется"):
                    await RevisionReworkService(other, second_runner).rework(post_id)
            return await super().run(*args, **kwargs)

    runner = ConcurrentRunner({"content": "Новая версия"})
    _post, version, _meta = await RevisionReworkService(db_session, runner).rework(post_id, owner)
    await db_session.commit()
    assert version.version_number == 2
    assert len(runner.calls) == 1
    assert second_runner.calls == []


async def test_ai_rework_requires_revision_status(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    runner = FakeRunner({"content": "Новый текст"})

    with pytest.raises(PostStateError):
        await RevisionReworkService(db_session, runner).rework(post.id, owner)


async def test_ai_rework_without_runner_is_honest_503_material(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)
    await service.request_revision(post.id, owner, "Поправь")

    with pytest.raises(AIUnavailable):
        await RevisionReworkService(db_session, None).rework(post.id, owner)
    # Пост остался на доработке, версия не подменена
    assert post.status == "REVISION"
    assert await service.current_version(post.id) is not None
    assert (await service.current_version(post.id)).version_number == 1


async def test_ai_rework_empty_content_is_error(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)
    await service.request_revision(post.id, owner, "Поправь")

    with pytest.raises(AdapterResponseError):
        await RevisionReworkService(db_session, FakeRunner({"title": "Только заголовок"})).rework(
            post.id, owner
        )
    assert post.status == "REVISION"


# =====================================================================
# Telegram-бот: кнопка «На доработку» и текстовый комментарий
# =====================================================================


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.answers: list[dict] = []

    async def send_message(self, chat_id, text, *, reply_markup=None):
        self.sent.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return {"message_id": 500 + len(self.sent)}

    async def edit_message_text(self, chat_id, message_id, text, *, reply_markup=None):
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text})
        return {"message_id": message_id}

    async def answer_callback_query(self, callback_query_id, *, text=None, show_alert=False):
        self.answers.append({"id": callback_query_id, "text": text})


def _revise_callback(token: str, from_id: int) -> dict:
    return {
        "update_id": 1,
        "callback_query": {
            "id": "cb-1",
            "from": {"id": from_id},
            "data": f"revise:{token}",
        },
    }


def _text_update(text: str, from_id: int = 555, chat_id: int = 555) -> dict:
    return {
        "update_id": 2,
        "message": {
            "message_id": 10,
            "from": {"id": from_id},
            "chat": {"id": chat_id},
            "text": text,
        },
    }


async def test_bot_revise_asks_for_comment_and_text_attaches_it(db_session) -> None:
    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )

    result = await service.handle_update(
        _revise_callback(notification.callback_token, from_id=555),
        owner_telegram_id=555,
    )
    await db_session.flush()
    assert result["handled"] is True
    assert post.status == "REVISION"
    assert notification.status == "revised"
    assert "Что исправить" in bot.sent[-1]["text"]

    text_result = await service.handle_text_update(
        _text_update("Сделай короче, убери пример"), allowed_user_ids={555}
    )
    await db_session.flush()
    assert text_result["handled"] is True
    assert text_result["action"] == "revision_comment"

    revision = await db_session.scalar(select(PostRevision).where(PostRevision.post_id == post.id))
    assert revision.comment == "Сделай короче, убери пример"
    assert post.revision_comment == "Сделай короче, убери пример"
    # No confirmation is sent until the caller commits.
    assert not any("Комментарий к доработке сохранён" in m["text"] for m in bot.sent)
    assert text_result["rework_status"] == "queued"
    assert post.status == "REVISION"
    job = await db_session.scalar(select(RevisionReworkJob))
    assert job.status == "queued"
    assert job.comment == revision.comment
    audit = await db_session.scalar(select(AuditLog).where(AuditLog.action == "revision_comment"))
    assert audit is not None and audit.entity_id == str(post.id)
    await db_session.commit()
    await service.confirm_text_update(text_result)
    assert "Комментарий к доработке сохранён" in bot.sent[-1]["text"]
    assert "в очередь" in bot.sent[-1]["text"]

    # Redelivery does not attach the same message to another revision.
    again = await service.handle_text_update(_text_update("Привет"), allowed_user_ids={555})
    assert again["handled"] is False
    assert again["reason"] == "duplicate_update"
    assert revision.comment == "Сделай короче, убери пример"


async def test_bot_comment_triggers_auto_rework(db_session, monkeypatch) -> None:
    """Комментарий к доработке из Telegram сразу запускает AI-доработку."""
    from app.services import auto_rework

    async def fake_build(session):
        return FakeRunner({"title": "Короче", "content": "Короткий текст без примера"})

    monkeypatch.setattr(auto_rework, "build_orchestrator", fake_build)

    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    await service.handle_update(
        _revise_callback(notification.callback_token, from_id=555), owner_telegram_id=555
    )

    result = await service.handle_text_update(_text_update("Сделай короче"), allowed_user_ids={555})
    assert result["handled"] is True
    assert result["rework_status"] == "queued"
    assert post.status == "REVISION"
    assert (await PostService(db_session).current_version(post.id)).version_number == 1
    await db_session.commit()
    outcome = await auto_rework.process_rework_queue()
    assert outcome["outcome"] == "succeeded"
    await db_session.refresh(post)
    assert post.status == "IN_REVIEW"
    version = await PostService(db_session).current_version(post.id)
    assert version.version_number == 2
    assert version.content == "Короткий текст без примера"
    revision = await db_session.scalar(select(PostRevision).where(PostRevision.post_id == post.id))
    assert revision.status == "addressed"


async def test_bot_dash_triggers_auto_rework_without_comment(db_session, monkeypatch) -> None:
    """«—» в ответ на вопрос бота — доработка без замечаний (AI переформатирует)."""
    from app.services import auto_rework

    calls: list[dict] = []

    async def fake_build(session):
        runner = FakeRunner({"title": "Т", "content": "Переформатированный текст"})
        calls.append({"runner": runner})
        return runner

    monkeypatch.setattr(auto_rework, "build_orchestrator", fake_build)

    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    notification = await service.notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    await service.handle_update(
        _revise_callback(notification.callback_token, from_id=555), owner_telegram_id=555
    )

    result = await service.handle_text_update(_text_update("—"), allowed_user_ids={555})
    assert result["rework_status"] == "queued"
    assert post.status == "REVISION"
    assert calls == []
    await db_session.commit()
    assert (await auto_rework.process_rework_queue())["outcome"] == "succeeded"
    await db_session.refresh(post)
    assert post.status == "IN_REVIEW"
    revision = await db_session.scalar(select(PostRevision).where(PostRevision.post_id == post.id))
    assert revision.comment is None
    assert revision.status == "addressed"
    assert calls[0]["runner"].calls[0]["payload"]["feedback"] == ""


async def test_api_revision_triggers_auto_rework(db_session, api_client, monkeypatch) -> None:
    """POST /revision commits a queue job before the worker calls AI."""
    from app.services import auto_rework

    async def fake_build(session):
        return FakeRunner({"title": "Коротко", "content": "Переписанный AI текст"})

    monkeypatch.setattr(auto_rework, "build_orchestrator", fake_build)

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    await db_session.commit()
    headers = _auth(_token(owner))
    resp = await api_client.post(
        "/api/v1/posts",
        json={"channel_id": str(channel.id), "title": "Тема", "content": "Исходный текст"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    post_id = resp.json()["id"]
    resp = await api_client.post(f"/api/v1/posts/{post_id}/submit", headers=headers)
    assert resp.status_code == 200, resp.text

    resp = await api_client.post(
        f"/api/v1/posts/{post_id}/revision",
        json={"comment": "Сократи вдвое"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "REVISION"
    assert body["rework_job"]["status"] == "queued"
    assert body["current_version"]["version_number"] == 1
    assert (await auto_rework.process_rework_queue())["outcome"] == "succeeded"
    resp = await api_client.get(f"/api/v1/posts/{post_id}", headers=headers)
    body = resp.json()
    assert body["status"] == "IN_REVIEW"
    assert body["rework_job"]["status"] == "succeeded"
    assert body["current_version"]["content"] == "Переписанный AI текст"


async def test_bot_text_without_open_revision_is_ignored(db_session) -> None:
    channel = await _channel(db_session)
    await _owner(db_session)
    await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)

    result = await service.handle_text_update(
        _text_update("Просто сообщение"), allowed_user_ids={555}
    )
    assert result["handled"] is False
    assert result["reason"] == "no_open_revision"
    assert bot.sent == []


async def test_bot_text_from_stranger_is_ignored(db_session) -> None:
    channel = await _channel(db_session)
    await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    await service.handle_update(
        _revise_callback(
            (
                await service.notify_post(
                    post.id, chat_id=555, dashboard_url="http://localhost:5173"
                )
            ).callback_token,
            from_id=555,
        ),
        owner_telegram_id=555,
    )

    result = await service.handle_text_update(
        _text_update("Чужой", from_id=999), allowed_user_ids={555}
    )
    assert result["reason"] == "not_allowed"


async def test_notification_shows_revision_comment(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)
    await service.request_revision(post.id, owner, "Убери пример с платьем")
    await service.update_content(post.id, content="Новый текст")
    await service.submit(post.id)

    bot = FakeBot()
    await ApprovalBotService(db_session, bot).notify_post(
        post.id, chat_id=555, dashboard_url="http://localhost:5173"
    )
    assert "Доработка, раунд 1" in bot.sent[-1]["text"]
    assert "Убери пример с платьем" in bot.sent[-1]["text"]


# =====================================================================
# API: /revision, /rework, /revisions
# =====================================================================


async def test_revision_api_flow(db_session, api_client, monkeypatch) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    editor = await _user(db_session, "editor@example.com", ["EDITOR"])
    viewer = await _user(db_session, "viewer@example.com", ["VIEWER"], telegram_id=999)
    await db_session.commit()

    owner_headers = _auth(_token(owner))
    editor_headers = _auth(_token(editor))
    viewer_headers = _auth(_token(viewer))

    resp = await api_client.post(
        "/api/v1/posts",
        json={"channel_id": str(channel.id), "title": "Тема", "content": "Исходный текст"},
        headers=owner_headers,
    )
    assert resp.status_code == 201, resp.text
    post_id = resp.json()["id"]
    resp = await api_client.post(f"/api/v1/posts/{post_id}/submit", headers=owner_headers)
    assert resp.status_code == 200, resp.text

    # Наблюдатель не может вернуть на доработку
    resp = await api_client.post(
        f"/api/v1/posts/{post_id}/revision",
        json={"comment": "Нельзя"},
        headers=viewer_headers,
    )
    assert resp.status_code == 403, resp.text

    # Редактор возвращает с комментарием
    resp = await api_client.post(
        f"/api/v1/posts/{post_id}/revision",
        json={"comment": "Сократи вдвое"},
        headers=editor_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "REVISION"
    assert body["revision_comment"] == "Сократи вдвое"
    assert body["revision_round"] == 1

    from app.services import auto_rework

    # Manual request with an active job is idempotent.
    resp = await api_client.post(f"/api/v1/posts/{post_id}/rework", headers=editor_headers)
    assert resp.status_code == 200
    assert resp.json()["rework_job"]["id"] == body["rework_job"]["id"]

    async def unavailable(session):
        return FakeRunner(error=AIUnavailable("not configured"))

    monkeypatch.setattr(auto_rework, "build_orchestrator", unavailable)
    assert (await auto_rework.process_rework_queue())["outcome"] == "failed"
    resp = await api_client.get(f"/api/v1/posts/{post_id}", headers=owner_headers)
    assert resp.json()["status"] == "REVISION"
    assert resp.json()["rework_job"]["status"] == "failed"

    async def ready(session):
        return FakeRunner({"title": "Коротко", "content": "Короткий текст без примера"})

    monkeypatch.setattr(auto_rework, "build_orchestrator", ready)
    resp = await api_client.post(f"/api/v1/posts/{post_id}/rework", headers=editor_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["rework_job"]["status"] == "queued"
    assert (await auto_rework.process_rework_queue())["outcome"] == "succeeded"
    resp = await api_client.get(f"/api/v1/posts/{post_id}", headers=owner_headers)
    body = resp.json()
    assert body["status"] == "IN_REVIEW"
    assert body["current_version"]["version_number"] == 2
    assert body["current_version"]["content"] == "Короткий текст без примера"
    assert body["current_version"]["title"] == "Коротко"
    assert body["rework_job"]["attempts"] == 2

    # История доработок: запрос закрыт версией 2
    resp = await api_client.get(f"/api/v1/posts/{post_id}/revisions", headers=owner_headers)
    assert resp.status_code == 200, resp.text
    revisions = resp.json()
    assert len(revisions) == 1
    assert revisions[0]["status"] == "addressed"
    assert revisions[0]["comment"] == "Сократи вдвое"
    assert revisions[0]["addressed_version_id"] == body["current_version"]["id"]


async def test_revision_api_validates_status(db_session, api_client) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    await db_session.commit()
    headers = _auth(_token(owner))

    resp = await api_client.post(
        "/api/v1/posts",
        json={"channel_id": str(channel.id), "title": "Черновик", "content": "Текст"},
        headers=headers,
    )
    post_id = resp.json()["id"]

    # Черновик нельзя вернуть на доработку
    resp = await api_client.post(f"/api/v1/posts/{post_id}/revision", json={}, headers=headers)
    assert resp.status_code == 409, resp.text

    # Нельзя доработать с AI то, что не на доработке
    resp = await api_client.post(f"/api/v1/posts/{post_id}/rework", headers=headers)
    assert resp.status_code == 409, resp.text

    # Несуществующий пост
    resp = await api_client.get(
        "/api/v1/posts/00000000-0000-0000-0000-000000000000/revisions", headers=headers
    )
    assert resp.status_code == 404


async def test_rework_rollback_keeps_text_update_replayable(db_session) -> None:
    from app.services.auto_rework import latest_rework_job

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    post_id = post.id
    await PostService(db_session).request_revision(post_id, owner)
    await db_session.commit()
    bot = FakeBot()
    service = ApprovalBotService(db_session, bot)
    result = await service.handle_text_update(
        _text_update("Новый комментарий"), allowed_user_ids={555}
    )
    assert result["rework_status"] == "queued"
    assert bot.sent == []
    await db_session.rollback()
    assert await latest_rework_job(db_session, post_id) is None
    assert (await PostService(db_session).open_revision(post_id)).comment is None
    result = await service.handle_text_update(
        _text_update("Новый комментарий"), allowed_user_ids={555}
    )
    assert result["rework_status"] == "queued"
    await db_session.commit()
    await service.confirm_text_update(result)
    assert len(bot.sent) == 1
    assert (await latest_rework_job(db_session, post_id)).status == "queued"


async def test_auto_and_explicit_rework_share_rate_limit(db_session, monkeypatch) -> None:
    from app.api import rate_limit
    from app.api.rate_limit import RateLimitDecision
    from app.services.auto_rework import enqueue_rework

    subjects = []

    async def deny(subject):
        subjects.append(subject)
        return RateLimitDecision(allowed=False, retry_after=20)

    monkeypatch.setattr(rate_limit, "check_ai_rate_limit", deny)
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    await PostService(db_session).request_revision(post.id, owner, "Поправь")
    job, retry = await enqueue_rework(db_session, post.id, owner, automatic=True)
    assert job.status == "rate_limited"
    assert retry == 20
    retry_job, retry = await enqueue_rework(db_session, post.id, owner, automatic=False)
    assert retry_job.id == job.id and retry_job.status == "rate_limited"
    assert retry == 20
    assert subjects == [f"user:{owner.id}", f"user:{owner.id}"]


async def test_rework_disabled_is_visible_and_manual_retry_is_available(
    db_session, monkeypatch
) -> None:
    from app.services.auto_rework import enqueue_rework

    monkeypatch.setattr(get_settings(), "auto_rework_enabled", False)
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    await PostService(db_session).request_revision(post.id, owner)
    job, _ = await enqueue_rework(db_session, post.id, owner, automatic=True)
    assert job.status == "disabled"
    assert job.error
    same, _ = await enqueue_rework(db_session, post.id, owner, automatic=False)
    assert same.id == job.id
    assert same.status == "queued" and not same.automatic


async def test_queue_skips_stale_version_before_ai_call(db_session, monkeypatch) -> None:
    from app.services import auto_rework

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    posts = PostService(db_session)
    await posts.request_revision(post.id, owner)
    queued, _ = await auto_rework.enqueue_rework(db_session, post.id, owner, automatic=True)
    assert queued.status == "queued"
    await posts.update_content(post.id, content="Ручная правка")
    await db_session.commit()
    runner = FakeRunner({"content": "НЕЛЬЗЯ применить"})

    async def build(session):
        return runner

    monkeypatch.setattr(auto_rework, "build_orchestrator", build)
    assert (await auto_rework.process_rework_queue())["outcome"] == "stale"
    assert runner.calls == []
    assert (await posts.current_version(post.id)).content == "Ручная правка"


async def test_worker_claim_is_unique_and_abandoned_attempt_needs_explicit_retry(
    db_session,
) -> None:
    import asyncio
    from datetime import UTC, datetime, timedelta

    from app.services import auto_rework

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    await PostService(db_session).request_revision(post.id, owner)
    job, _ = await auto_rework.enqueue_rework(db_session, post.id, owner, automatic=True)
    job_id = job.id
    await db_session.commit()
    claimed = await asyncio.gather(auto_rework.claim_rework_job(), auto_rework.claim_rework_job())
    assert claimed.count(job_id) == 1
    assert claimed.count(None) == 1
    await db_session.refresh(job)
    assert job.status == "running"
    job.started_at = datetime.now(UTC) - timedelta(seconds=auto_rework.ABANDONED_SECONDS + 1)
    await db_session.commit()
    assert await auto_rework.recover_abandoned_rework() == 1
    assert await auto_rework.claim_rework_job() is None
    await db_session.refresh(job)
    assert job.status == "failed"
    assert job.error
    retried, _ = await auto_rework.enqueue_rework(db_session, post.id, owner, automatic=False)
    assert retried.id == job_id and retried.status == "queued"
