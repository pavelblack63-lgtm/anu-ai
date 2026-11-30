"""API-тесты настроек провайдеров (§9): только OWNER пишет, секреты не утекают."""

from __future__ import annotations

from app.adapters.errors import AdapterResponseError
from app.adapters.media.base import ImageSearchResult
from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import User
from app.services.auth import create_owner

SEARCH_PAYLOAD = {"provider": "pexels", "api_key": "pexels-secret-987654"}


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
    owner = await create_owner(db_session, email="owner@providers.test", password="secret123")
    await db_session.commit()
    return owner


async def test_status_readable_in_dev_mode(api_client):
    # В dev-режиме (AUTH_REQUIRED=false) статус доступен без токена,
    # но секретов в ответе быть не может.
    response = await api_client.get("/api/v1/settings/providers")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "image_search",
        "image_generation",
        "llm",
        "available_image_search_providers",
    }
    assert "api_key_hint" in response.text  # подсказка есть, самого ключа нет


async def test_save_requires_owner(api_client):
    response = await api_client.put("/api/v1/settings/providers/image-search", json=SEARCH_PAYLOAD)
    assert response.status_code in {401, 403}


async def test_owner_saves_search_and_secret_stays_hidden(api_client, db_session):
    owner = await _owner(db_session)
    headers = _auth(owner)

    saved = await api_client.put(
        "/api/v1/settings/providers/image-search", json=SEARCH_PAYLOAD, headers=headers
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["configured"] is True
    assert body["provider"] == "pexels"
    assert body["provider_label"] == "Pexels"
    assert body["api_key_hint"] == "…7654"
    assert body["source"] == "database"
    assert "pexels-secret-987654" not in saved.text

    status_response = await api_client.get("/api/v1/settings/providers", headers=headers)
    assert status_response.status_code == 200
    status_body = status_response.json()
    assert status_body["image_search"]["configured"] is True
    assert status_body["image_search"]["api_key_hint"] == "…7654"
    assert "pexels-secret-987654" not in status_response.text
    assert status_body["available_image_search_providers"] == {"pexels": "Pexels"}

    public = await api_client.get("/api/v1/settings/public")
    assert public.json()["image_search_configured"] is True


async def test_generation_save_and_validate(api_client, db_session):
    owner = await _owner(db_session)
    headers = _auth(owner)

    bad = await api_client.put(
        "/api/v1/settings/providers/image-generation",
        json={"base_url": "anymodel.org/v1", "model": "m", "api_key": "gen-key-1234567"},
        headers=headers,
    )
    assert bad.status_code == 422

    good = await api_client.put(
        "/api/v1/settings/providers/image-generation",
        json={
            "base_url": "https://anymodel.org/v1",
            "model": "img-model",
            "api_key": "gen-key-1234567",
        },
        headers=headers,
    )
    assert good.status_code == 200, good.text
    body = good.json()
    assert body["configured"] is True
    assert body["model"] == "img-model"
    assert body["api_key_hint"] == "…4567"
    assert "gen-key-1234567" not in good.text


async def test_search_test_endpoint_success(api_client, db_session, monkeypatch):
    owner = await _owner(db_session)
    headers = _auth(owner)
    await api_client.put(
        "/api/v1/settings/providers/image-search", json=SEARCH_PAYLOAD, headers=headers
    )

    class FakeAdapter:
        def __init__(self, api_key, **kwargs):
            self.api_key = api_key

        async def search(self, query, *, limit=10, orientation=None):
            return [
                ImageSearchResult(
                    provider="pexels", provider_id="1", source_url="https://example.test/1.jpg"
                )
            ]

        async def aclose(self):
            return None

    monkeypatch.setattr("app.api.routes.settings_routes.PexelsImageSearchAdapter", FakeAdapter)

    response = await api_client.post(
        "/api/v1/settings/providers/image-search/test", headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["results"] == 1


async def test_search_test_endpoint_reports_provider_error(api_client, db_session, monkeypatch):
    owner = await _owner(db_session)
    headers = _auth(owner)
    await api_client.put(
        "/api/v1/settings/providers/image-search", json=SEARCH_PAYLOAD, headers=headers
    )

    class FailingAdapter:
        def __init__(self, api_key, **kwargs):
            pass

        async def search(self, query, *, limit=10, orientation=None):
            raise AdapterResponseError("Pexels отклонил ключ (HTTP 401)")

        async def aclose(self):
            return None

    monkeypatch.setattr("app.api.routes.settings_routes.PexelsImageSearchAdapter", FailingAdapter)

    response = await api_client.post(
        "/api/v1/settings/providers/image-search/test", headers=headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "отклонил ключ" in body["detail"]


async def test_search_test_without_settings(api_client, db_session):
    owner = await _owner(db_session)
    response = await api_client.post(
        "/api/v1/settings/providers/image-search/test", headers=_auth(owner)
    )
    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert "не настроен" in response.json()["detail"]
