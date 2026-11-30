"""API-тесты управления моделями (§10): секреты не утекают, назначения работают."""

from __future__ import annotations

from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import User
from app.services.auth import create_owner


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
    owner = await create_owner(db_session, email="owner@models.test", password="secret123")
    await db_session.commit()
    return owner


PAYLOAD = {
    "name": "openai-text",
    "provider": "openai",
    "model": "gpt-4o-mini",
    "purpose": "text",
    "api_key": "sk-live-very-secret-4321",
    "priority": 1,
    "max_tokens": 4000,
    "temperature": 0.5,
    "timeout_seconds": 45,
    "input_cost_per_1k": 0.15,
    "output_cost_per_1k": 0.6,
}


async def test_create_requires_owner_token(api_client):
    response = await api_client.post("/api/v1/models", json=PAYLOAD)
    assert response.status_code in {401, 403}


async def test_create_and_read_never_return_key(api_client, db_session):
    owner = await _owner(db_session)

    created = await api_client.post("/api/v1/models", json=PAYLOAD, headers=_auth(owner))
    assert created.status_code == 201, created.text
    body = created.json()

    assert "api_key" not in body
    assert body["api_key_hint"] == "…4321"
    assert body["has_api_key"] is True
    assert "sk-live-very-secret-4321" not in created.text

    listed = await api_client.get("/api/v1/models")
    assert listed.status_code == 200
    assert "sk-live-very-secret-4321" not in listed.text
    assert listed.json()[0]["purpose"] == "text"

    single = await api_client.get(f"/api/v1/models/{body['id']}")
    assert single.status_code == 200
    assert "sk-live-very-secret-4321" not in single.text


async def test_purposes_report_effective_source(api_client, db_session):
    owner = await _owner(db_session)
    await api_client.post("/api/v1/models", json=PAYLOAD, headers=_auth(owner))

    response = await api_client.get("/api/v1/models/purposes")
    assert response.status_code == 200
    purposes = {item["purpose"]: item for item in response.json()}
    assert set(purposes) == {
        "primary",
        "text",
        "research",
        "classification",
        "embeddings",
        "vision",
        "fact_check",
    }
    assert purposes["text"]["source"] == "database"
    assert purposes["text"]["model"] == "gpt-4o-mini"
    assert purposes["text"]["host"] == "api.openai.com"
    assert purposes["vision"]["source"] in {"env", "none"}


async def test_resolve_chain_fallback_order(api_client, db_session):
    owner = await _owner(db_session)
    headers = _auth(owner)
    await api_client.post("/api/v1/models", json=PAYLOAD, headers=headers)
    await api_client.post(
        "/api/v1/models",
        json={**PAYLOAD, "name": "openai-text-backup", "priority": 2, "model": "gpt-4o"},
        headers=headers,
    )

    response = await api_client.get("/api/v1/models/resolve/text")
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "database"
    assert data["models"] == ["gpt-4o-mini", "gpt-4o"]

    unknown = await api_client.get("/api/v1/models/resolve/summarize")
    assert unknown.status_code == 422


async def test_duplicate_priority_returns_422(api_client, db_session):
    owner = await _owner(db_session)
    headers = _auth(owner)
    created = await api_client.post("/api/v1/models", json=PAYLOAD, headers=headers)
    assert created.status_code == 201

    duplicate = await api_client.post(
        "/api/v1/models", json={**PAYLOAD, "name": "another"}, headers=headers
    )
    assert duplicate.status_code == 422
    assert "priority" in duplicate.json()["detail"]


async def test_update_and_delete_config(api_client, db_session):
    owner = await _owner(db_session)
    headers = _auth(owner)
    created = await api_client.post("/api/v1/models", json=PAYLOAD, headers=headers)
    config_id = created.json()["id"]

    patched = await api_client.patch(
        f"/api/v1/models/{config_id}", json={"enabled": False, "priority": 4}, headers=headers
    )
    assert patched.status_code == 200
    assert patched.json()["enabled"] is False

    deleted = await api_client.delete(f"/api/v1/models/{config_id}", headers=headers)
    assert deleted.status_code == 204
    assert (await api_client.get(f"/api/v1/models/{config_id}")).status_code == 404


async def test_test_connection_without_key(api_client, db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "anymodel_api_key", "")

    owner = await _owner(db_session)
    headers = _auth(owner)
    config_id = (
        await api_client.post(
            "/api/v1/models", json={**PAYLOAD, "api_key": None}, headers=headers
        )
    ).json()["id"]

    response = await api_client.post(f"/api/v1/models/{config_id}/test", headers=headers)
    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert "Нет API-ключа" in response.json()["detail"]


async def test_delete_requires_owner_token(api_client, db_session):
    owner = await _owner(db_session)
    config_id = (
        await api_client.post("/api/v1/models", json=PAYLOAD, headers=_auth(owner))
    ).json()["id"]

    assert (await api_client.delete(f"/api/v1/models/{config_id}")).status_code in {401, 403}


# ------------------------------------------------ Журнал вызовов и затраты


async def test_calls_journal_and_usage_endpoints(api_client, db_session):
    from app.services.model_calls import CallOutcome, CallRecorder

    owner = await _owner(db_session)
    headers = _auth(owner)
    created = await api_client.post("/api/v1/models", json=PAYLOAD, headers=headers)
    assert created.status_code == 201

    recorder = CallRecorder()
    await recorder.record(
        CallOutcome(
            provider="openai",
            model="gpt-4o-mini",
            status="ok",
            prompt_tokens=1000,
            completion_tokens=1000,
            latency_ms=120,
        )
    )
    await recorder.record(
        CallOutcome(provider="openai", model="gpt-4o-mini", status="error", error="timeout")
    )

    calls = await api_client.get("/api/v1/models/calls", params={"model": "gpt-4o-mini"})
    assert calls.status_code == 200
    body = calls.json()
    assert len(body) == 2
    assert {item["status"] for item in body} == {"ok", "error"}
    # 1000/1000 * 0.15 + 1000/1000 * 0.6 = 0.75
    assert any(item["total_cost"] == 0.75 for item in body)

    errors_only = await api_client.get("/api/v1/models/calls", params={"status": "error"})
    assert errors_only.status_code == 200
    assert len(errors_only.json()) == 1

    usage = await api_client.get("/api/v1/models/usage", params={"days": 1})
    assert usage.status_code == 200
    summary = usage.json()
    assert summary["calls"] == 2
    assert summary["errors"] == 1
    assert summary["prompt_tokens"] == 1000
    assert summary["total_cost"] == 0.75
    assert summary["by_model"][0]["model"] == "gpt-4o-mini"
    assert summary["currency"] == "USD"
