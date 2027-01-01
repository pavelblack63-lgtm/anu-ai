"""Тесты полного цикла доработки публикаций.

IN_REVIEW --«На доработку»--> REVISION (открытый PostRevision + комментарий)
REVISION --правка/AI rework--> новая версия --> submit --> IN_REVIEW.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.adapters.errors import AdapterResponseError, AIUnavailable
from app.adapters.media.base import GeneratedImage
from app.agents.orchestrator import AIResult
from app.api.deps import get_orchestrator
from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import AuditLog, Channel, MediaAsset, PostRevision, User
from app.main import app
from app.services.approval_bot import ApprovalBotService
from app.services.auth import create_owner, create_user
from app.services.posts import ApprovalPermissionError, PostService, PostStateError
from app.services.revisions import RevisionReworkService


class FakeRunner:
    llm = None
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


class FakeImageProvider:
    """Дублёр генератора изображений: отдаёт фиктивный PNG и помнит промпт."""

    provider_name = "fake-gen"

    def __init__(self) -> None:
        self.prompts: list[tuple[str, int, int]] = []

    async def generate(self, prompt: str, *, width: int = 1024, height: int = 1024):
        self.prompts.append((prompt, width, height))
        return GeneratedImage(
            provider="fake-gen",
            image_bytes=b"\x89PNG\r\n\x1a\n-reworked",
            mime_type="image/png",
            prompt=prompt,
            width=width,
            height=height,
        )

    async def aclose(self) -> None:
        return None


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
    assert any("Комментарий к доработке сохранён" in m["text"] for m in bot.sent)
    # В тестах LLM не настроен: AI-доработка честно не запустилась, пост остался REVISION
    assert text_result["auto_reworked"] is False
    assert bot.sent[-1]["text"].startswith("⚠️")
    assert post.status == "REVISION"
    audit = await db_session.scalar(select(AuditLog).where(AuditLog.action == "revision_comment"))
    assert audit is not None and audit.entity_id == str(post.id)

    # Второе сообщение не перезаписывает комментарий ревьюера
    again = await service.handle_text_update(_text_update("Привет"), allowed_user_ids={555})
    assert again["handled"] is False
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
    await db_session.flush()
    assert result["handled"] is True
    assert result["auto_reworked"] is True
    assert post.status == "IN_REVIEW"
    service_posts = PostService(db_session)
    version = await service_posts.current_version(post.id)
    assert version is not None
    assert version.version_number == 2
    assert version.content == "Короткий текст без примера"
    revision = await db_session.scalar(select(PostRevision).where(PostRevision.post_id == post.id))
    assert revision.status == "addressed"
    assert bot.sent[-1]["text"].startswith("🤖")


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
    await db_session.flush()
    assert result["auto_reworked"] is True
    assert post.status == "IN_REVIEW"
    revision = await db_session.scalar(select(PostRevision).where(PostRevision.post_id == post.id))
    assert revision.comment is None
    assert revision.status == "addressed"
    assert calls[0]["runner"].calls[0]["payload"]["feedback"] == ""


async def test_api_revision_triggers_auto_rework(db_session, api_client, monkeypatch) -> None:
    """POST /revision с комментарием сразу возвращает уже переписанную версию v2."""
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
    assert body["status"] == "IN_REVIEW"
    assert body["current_version"]["version_number"] == 2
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


async def test_revision_api_flow(db_session, api_client) -> None:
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

    # Без настроенного AI — честный 503, пост не ломается
    resp = await api_client.post(f"/api/v1/posts/{post_id}/rework", headers=editor_headers)
    assert resp.status_code == 503, resp.text

    # С дублёром оркестратора AI создаёт версию 2 и возвращает на согласование
    app.dependency_overrides[get_orchestrator] = lambda: FakeRunner(
        {"title": "Коротко", "content": "Короткий текст без примера"}
    )
    try:
        resp = await api_client.post(f"/api/v1/posts/{post_id}/rework", headers=editor_headers)
    finally:
        app.dependency_overrides.pop(get_orchestrator, None)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "IN_REVIEW"
    assert body["current_version"]["version_number"] == 2
    assert body["current_version"]["content"] == "Короткий текст без примера"
    assert body["current_version"]["title"] == "Коротко"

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


# =====================================================================
# Доработка фото по комментарию ревьюера
# =====================================================================


async def test_rework_replaces_photo_when_comment_asks(db_session, tmp_path, monkeypatch) -> None:
    """Комментарий про фото («без человека») → новое фото, а не только текст."""
    from app.services import revisions

    provider = FakeImageProvider()

    async def fake_build(session):
        return provider

    monkeypatch.setattr(revisions, "build_image_generation_provider", fake_build)
    monkeypatch.setattr(get_settings(), "media_root", str(tmp_path))

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)
    await service.request_revision(post.id, owner, "убрать фото с человеком и добавить фото без")
    await db_session.flush()

    runner = FakeRunner(
        {
            "title": "Капсула",
            "content": "Текст \n\nпокороче",
            "media_action": "replace",
            "image_prompt": "Пальто на вешалке у окна, без людей, мягкий дневной свет",
        }
    )
    result_post, version, _meta = await RevisionReworkService(db_session, runner).rework(post.id)
    await db_session.flush()

    assert result_post.status == "IN_REVIEW"
    assert version.version_number == 2
    assert len(version.media_ids) == 1
    assert provider.prompts == [
        ("Пальто на вешалке у окна, без людей, мягкий дневной свет", 1024, 1536)
    ]
    # В payload модели ушли комментарий и текущие промпты фото, а не только текст
    payload = runner.calls[0]["payload"]
    assert "фото с человеком" in payload["feedback"]
    assert "image_prompt" in payload["expected_output"]
    assert payload["has_media"] is False
    asset = await db_session.get(MediaAsset, uuid.UUID(version.media_ids[0]))
    assert asset is not None and asset.rights_status == "owned"
    assert asset.source_type == "generated"
    assert asset.prompt.startswith("Пальто на вешалке")


async def test_rework_removes_photo_when_comment_asks(db_session) -> None:
    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)
    asset = MediaAsset(
        channel_id=channel.id,
        identity="generated:test-photo",
        kind="generated_image",
        source_type="generated",
        provider="fake-gen",
        status="copied",
        local_path="aa/aa.png",
        rights_status="owned",
    )
    db_session.add(asset)
    await db_session.flush()
    await service.update_content(post.id, media_ids=[str(asset.id)])
    await service.submit(post.id)
    await service.request_revision(post.id, owner, "убери фото совсем")
    await db_session.flush()

    runner = FakeRunner(
        {"title": "Капсула", "content": "Текст", "media_action": "remove", "image_prompt": None}
    )
    result_post, version, meta = await RevisionReworkService(db_session, runner).rework(post.id)
    await db_session.flush()

    assert result_post.status == "IN_REVIEW"
    assert version.media_ids == []
    assert meta["media_action"] == "remove"


async def test_rework_photo_request_without_provider_keeps_revision(
    db_session, monkeypatch
) -> None:
    """Фото просят, а генератор не настроен → не «аддессим» молча, пост остаётся REVISION."""
    from app.services import revisions

    async def no_provider(session):
        return None

    monkeypatch.setattr(revisions, "build_image_generation_provider", no_provider)

    channel = await _channel(db_session)
    owner = await _owner(db_session)
    post = await _post_in_review(db_session, channel.id)
    service = PostService(db_session)
    await service.request_revision(post.id, owner, "добавь фото без человека")
    await db_session.flush()

    runner = FakeRunner(
        {
            "title": "Капсула",
            "content": "Текст",
            "media_action": "replace",
            "image_prompt": "Пальто на вешалке, без людей",
        }
    )
    with pytest.raises(AIUnavailable):
        await RevisionReworkService(db_session, runner).rework(post.id)
    await db_session.refresh(post)
    assert post.status == "REVISION"
    assert len(await service.list_versions(post.id)) == 1
    assert (await service.open_revision(post.id)) is not None
