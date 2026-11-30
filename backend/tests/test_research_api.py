"""API-тесты Research Engine (§6.4)."""

from __future__ import annotations

from app.core.config import get_settings
from app.core.security import create_access_token
from app.domain.models import Channel, Post, User
from app.services.auth import create_owner, create_user


def _token(user: User) -> str:
    settings = get_settings()
    token, _ = create_access_token(
        user.id,
        secret=settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
        expires_minutes=30,
    )
    return token


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(user)}"}


async def _post(session) -> Post:
    channel = Channel(telegram_id=3224099327, title="API Research", channel_type="public_channel")
    session.add(channel)
    await session.flush()
    post = Post(channel_id=channel.id, title="Пост с исследованием", status="DRAFT")
    session.add(post)
    # commit: API-запросы идут через другое соединение и не видят незакоммиченные строки
    await session.commit()
    return post


SOURCE = {
    "title": "McKinsey: State of Fashion 2026",
    "url": "https://mckinsey.com/industries/retail/our-insights/state-of-fashion-2026",
    "summary": "Ежегодный обзор fashion-индустрии: спрос, каналы, маржинальность.",
    "source_type": "study",
    "trust_level": 5,
    "author": "McKinsey & Company",
    "topics": ["fashion", "market"],
}


async def test_create_list_get_update_delete_source(api_client):
    created = await api_client.post("/api/v1/research/sources", json=SOURCE)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["url"] == SOURCE["url"]
    assert body["accessed_at"] is not None

    listed = await api_client.get("/api/v1/research/sources", params={"min_trust": 5})
    assert listed.status_code == 200
    assert any(item["id"] == body["id"] for item in listed.json())

    single = await api_client.get(f"/api/v1/research/sources/{body['id']}")
    assert single.status_code == 200

    patched = await api_client.patch(
        f"/api/v1/research/sources/{body['id']}", json={"trust_level": 4}
    )
    assert patched.status_code == 200
    assert patched.json()["trust_level"] == 4

    deleted = await api_client.delete(f"/api/v1/research/sources/{body['id']}")
    assert deleted.status_code == 204

    missing = await api_client.get(f"/api/v1/research/sources/{body['id']}")
    assert missing.status_code == 404


async def test_placeholder_url_returns_422(api_client):
    response = await api_client.post(
        "/api/v1/research/sources", json={**SOURCE, "url": "https://example.com/fake"}
    )
    assert response.status_code == 422
    assert "заглушки" in response.json()["detail"]


async def test_duplicate_source_returns_422(api_client):
    assert (await api_client.post("/api/v1/research/sources", json=SOURCE)).status_code == 201
    duplicate = await api_client.post("/api/v1/research/sources", json=SOURCE)
    assert duplicate.status_code == 422


async def test_claim_flow_attach_and_post_summary(api_client, db_session):
    post = await _post(db_session)
    source_id = (await api_client.post("/api/v1/research/sources", json=SOURCE)).json()["id"]

    claim = await api_client.post(
        f"/api/v1/research/sources/{source_id}/claims",
        json={
            "text": "Спрос на верхнюю одежду вырос на 12% за 2025 год",
            "claim_type": "FACT",
        },
    )
    assert claim.status_code == 201, claim.text
    claim_body = claim.json()
    assert claim_body["verified"] is False
    assert claim_body["source"]["id"] == source_id

    attached = await api_client.post(
        f"/api/v1/research/claims/{claim_body['id']}/attach",
        json={"post_id": str(post.id)},
    )
    assert attached.status_code == 200
    assert attached.json()["post_id"] == str(post.id)

    summary = await api_client.get(f"/api/v1/research/posts/{post.id}")
    assert summary.status_code == 200
    data = summary.json()
    assert data["total"] == 1
    assert data["by_type"] == {"FACT": 1}
    assert data["unverified"] == 1

    filtered = await api_client.get(
        "/api/v1/research/claims", params={"post_id": str(post.id), "claim_type": "FACT"}
    )
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1


async def test_metric_claim_requires_evidence_source(api_client):
    source_id = (
        await api_client.post(
            "/api/v1/research/sources",
            json={**SOURCE, "source_type": "article", "trust_level": 5},
        )
    ).json()["id"]

    response = await api_client.post(
        f"/api/v1/research/sources/{source_id}/claims",
        json={"text": "Маржинальность сегмента выросла на 8%", "claim_type": "FACT"},
    )
    assert response.status_code == 422
    assert "statistics" in response.json()["detail"]


async def test_verify_claim_requires_owner(api_client, db_session):
    editor = await create_user(
        db_session,
        email="editor@research.test",
        display_name="Editor",
        password="secret123",
        role_codes=["EDITOR"],
    )
    owner = await create_owner(db_session, email="owner@research2.test", password="secret123")
    await db_session.commit()

    source_id = (await api_client.post("/api/v1/research/sources", json=SOURCE)).json()["id"]
    claim_id = (
        await api_client.post(
            f"/api/v1/research/sources/{source_id}/claims",
            json={"text": "Рынок вырос на 7% за год", "claim_type": "FACT"},
        )
    ).json()["id"]

    forbidden = await api_client.post(
        f"/api/v1/research/claims/{claim_id}/verify", headers=_auth(editor)
    )
    assert forbidden.status_code == 403

    ok = await api_client.post(
        f"/api/v1/research/claims/{claim_id}/verify", headers=_auth(owner)
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["verified"] is True
    assert ok.json()["verified_by_id"] == str(owner.id)


async def test_claim_update_validation_and_delete(api_client):
    source_id = (
        await api_client.post(
            "/api/v1/research/sources",
            json={**SOURCE, "source_type": "statistics", "trust_level": 5},
        )
    ).json()["id"]
    claim_id = (
        await api_client.post(
            f"/api/v1/research/sources/{source_id}/claims",
            json={"text": "Спрос вырос на 5%", "claim_type": "FACT"},
        )
    ).json()["id"]

    bad = await api_client.patch(
        f"/api/v1/research/claims/{claim_id}", json={"claim_type": "RUMOR"}
    )
    assert bad.status_code == 422

    good = await api_client.patch(
        f"/api/v1/research/claims/{claim_id}",
        json={"text": "Спрос вырос на 6% по данным за квартал", "claim_type": "INTERPRETATION"},
    )
    assert good.status_code == 200
    assert good.json()["claim_type"] == "INTERPRETATION"

    assert (await api_client.delete(f"/api/v1/research/claims/{claim_id}")).status_code == 204
    assert (await api_client.get(f"/api/v1/research/claims/{claim_id}")).status_code == 404


async def test_post_summary_for_missing_post_returns_404(api_client):
    response = await api_client.get(
        "/api/v1/research/posts/00000000-0000-0000-0000-000000000000"
    )
    assert response.status_code == 404
    assert "не найдена" in response.json()["detail"]
