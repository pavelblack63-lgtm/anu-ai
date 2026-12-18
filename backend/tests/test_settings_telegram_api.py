"""Настройки Telegram-бота и публикации из UI (§9): секреты, права, проверки."""

from __future__ import annotations

from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import User
from app.services.app_settings import AppSettingsError, AppSettingsService
from app.services.auth import create_owner

BOT_TOKEN = "123456789:AAHfake_token_for_tests_123456"
PUB_TOKEN = "987654321:AAFfake_publish_token_1234567"


def _auth(user: User) -> dict[str, str]:
    settings = get_settings()
    token, _ = create_access_token(
        user.id,
        secret=settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
        expires_minutes=30,
    )
    return {"Authorization": f"Bearer {token}"}


async def _owner(db_session) -> User:
    owner = await create_owner(db_session, email="owner@tg-settings.test", password="secret123")
    await db_session.commit()
    return owner


# --------------------------------------------------------------- сервис


async def test_telegram_saved_encrypted_with_hint(db_session, monkeypatch):
    from app.core.config import get_settings as real_settings

    settings = real_settings()
    monkeypatch.setattr(settings, "telegram_bot_token", "")
    monkeypatch.setattr(settings, "telegram_owner_user_id", None)

    service = AppSettingsService(db_session)
    await service.save_telegram(
        bot_token=BOT_TOKEN, owner_user_id=777, dashboard_url="https://manu.example"
    )
    await db_session.commit()

    from sqlalchemy import select

    from app.domain.models import AppSetting
    from app.services.app_settings import KEY_TG_BOT_TOKEN

    row = await db_session.scalar(select(AppSetting).where(AppSetting.key == KEY_TG_BOT_TOKEN))
    assert row is not None and row.is_secret is True
    assert BOT_TOKEN not in (row.value or "")

    resolved = await service.telegram()
    assert resolved.bot_token == BOT_TOKEN
    assert resolved.bot_token_hint == "…3456"
    assert resolved.owner_user_id == 777
    assert resolved.dashboard_url == "https://manu.example"
    assert resolved.configured is True
    assert resolved.source == "database"


async def test_invalid_tokens_and_channel_rejected(db_session):
    service = AppSettingsService(db_session)
    for bad in ("нет-двоеточия", "123:short"):
        try:
            await service.save_telegram(bot_token=bad)
        except AppSettingsError:
            continue
        raise AssertionError(f"токен {bad!r} должен быть отклонён")

    try:
        await service.save_publishing(channel="просто текст")
    except AppSettingsError:
        pass
    else:
        raise AssertionError("некорректный канал должен быть отклонён")


async def test_channel_link_normalized(db_session):
    service = AppSettingsService(db_session)
    await service.save_publishing(token=PUB_TOKEN, channel="https://t.me/manustylist")
    await db_session.commit()

    resolved = await service.publishing()
    assert resolved.channel == "@manustylist"
    assert resolved.token_hint == "…4567"
    assert resolved.configured is True


async def test_env_used_when_db_empty(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "telegram_bot_token", "111:envtoken_aaaaaaaaaaaaaaaa")
    monkeypatch.setattr(settings, "telegram_owner_user_id", 999)
    monkeypatch.setattr(settings, "telegram_publish_token", "222:envpub_bbbbbbbbbbbbbbbbb")
    monkeypatch.setattr(settings, "telegram_publish_channel", "@envchannel")

    service = AppSettingsService(db_session)
    tg = await service.telegram()
    pub = await service.publishing()
    assert tg.bot_token.endswith("aaaaaaaaaaaaaaaa")
    assert tg.owner_user_id == 999
    assert tg.source == "env"
    assert pub.channel == "@envchannel"
    assert pub.source == "env"


# ------------------------------------------------------------------ API


async def test_save_requires_owner(api_client):
    resp = await api_client.put("/api/v1/settings/telegram", json={"bot_token": BOT_TOKEN})
    assert resp.status_code in {401, 403}


async def test_owner_saves_bot_and_status_reflects(api_client, db_session):
    owner = await _owner(db_session)
    headers = _auth(owner)

    saved = await api_client.put(
        "/api/v1/settings/telegram",
        json={"bot_token": BOT_TOKEN, "owner_user_id": 555, "dashboard_url": "https://manu.test"},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["configured"] is True
    assert body["bot_token_hint"] == "…3456"
    assert body["owner_user_id"] == 555
    assert body["source"] == "database"
    assert BOT_TOKEN not in saved.text

    status = (await api_client.get("/api/v1/telegram/status", headers=headers)).json()
    assert status["owner_configured"] is True
    assert status["owner_user_id"] == 555
    assert status["bot_token_hint"] == "…3456"
    assert BOT_TOKEN not in str(status)


async def test_owner_saves_publishing(api_client, db_session):
    owner = await _owner(db_session)
    headers = _auth(owner)

    saved = await api_client.put(
        "/api/v1/settings/publishing",
        json={"token": PUB_TOKEN, "channel": "t.me/manustylist"},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["configured"] is True
    assert body["channel"] == "@manustylist"
    assert body["token_hint"] == "…4567"

    status = (await api_client.get("/api/v1/publishing/status", headers=headers)).json()
    assert status["token_configured"] is True
    assert status["channel"] == "@manustylist"


async def test_telegram_test_endpoint_success(api_client, db_session, monkeypatch):
    owner = await _owner(db_session)
    headers = _auth(owner)
    await api_client.put(
        "/api/v1/settings/telegram", json={"bot_token": BOT_TOKEN}, headers=headers
    )

    class FakeBot:
        def __init__(self, token, **kwargs):
            self.token = token

        async def get_me(self):
            return {"id": 123456789, "username": "manu_editor_bot", "first_name": "MANU"}

        async def get_chat(self, chat_id):
            return {"id": -1001234567890, "title": "MANU Style", "type": "channel"}

        async def aclose(self):
            return None

    monkeypatch.setattr("app.api.routes.settings_routes.HttpTelegramBot", FakeBot)

    resp = await api_client.post("/api/v1/settings/telegram/test", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert "manu_editor_bot" in body["detail"]

    # @username подхватился автоматически
    status = (await api_client.get("/api/v1/telegram/status", headers=headers)).json()
    assert status["bot_username"] == "manu_editor_bot"


async def test_telegram_test_without_token(api_client, db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "telegram_bot_token", "")
    owner = await _owner(db_session)

    resp = await api_client.post(
        "/api/v1/settings/telegram/test", headers=_auth(owner)
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "не задан" in resp.json()["detail"]


async def test_publishing_test_endpoint(api_client, db_session, monkeypatch):
    owner = await _owner(db_session)
    headers = _auth(owner)
    await api_client.put(
        "/api/v1/settings/publishing",
        json={"token": PUB_TOKEN, "channel": "@manustylist"},
        headers=headers,
    )

    class FakeBot:
        def __init__(self, token, **kwargs):
            self.token = token

        async def get_me(self):
            return {"id": 1, "username": "manu_editor_bot"}

        async def get_chat(self, chat_id):
            return {"id": -1001234567890, "title": "MANU Style", "type": "channel"}

        async def aclose(self):
            return None

    monkeypatch.setattr("app.api.routes.settings_routes.HttpTelegramBot", FakeBot)

    resp = await api_client.post("/api/v1/settings/publishing/test", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert "MANU Style" in body["detail"]
