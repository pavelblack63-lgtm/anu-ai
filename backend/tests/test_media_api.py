"""API-тесты медиатеки: ингест, права, usage-check, поиск и генерация."""

from __future__ import annotations

import uuid

import pytest

from app.adapters.media.base import GeneratedImage, ImageSearchResult
from app.adapters.storage.local import LocalStorageAdapter
from app.api.deps import (
    get_image_generation_provider,
    get_image_search_provider,
    get_storage_adapter,
)
from app.domain.models import Channel, MediaAsset
from app.main import app


@pytest.fixture
def overrides(tmp_path):
    previous = dict(app.dependency_overrides)
    app.dependency_overrides = dict(previous)
    storage = LocalStorageAdapter(
        tmp_path / "store",
        max_bytes=1024 * 1024,
        allowed_mime={"image/png", "image/jpeg"},
    )
    app.dependency_overrides[get_storage_adapter] = lambda: storage
    yield app.dependency_overrides
    app.dependency_overrides = previous


class FakeSearchProvider:
    provider_name = "fake-search"

    async def search(self, query, *, limit=10, orientation=None):
        return [
            ImageSearchResult(
                provider="fake-search",
                provider_id="1",
                source_url="https://images.example/1.jpg",
                thumbnail_url="https://images.example/1-thumb.jpg",
                author="Author",
                license_name="CC0",
                license_url="https://images.example/license",
                width=1200,
                height=800,
            )
        ][:limit]

    async def aclose(self) -> None:
        return None


class FakeGenerationProvider:
    provider_name = "fake-gen"

    async def generate(self, prompt, *, width=1024, height=1024):
        return GeneratedImage(
            provider="fake-gen",
            image_bytes=b"\x89PNG\r\n\x1a\n-fake",
            mime_type="image/png",
            prompt=prompt,
            width=width,
            height=height,
        )

    async def aclose(self) -> None:
        return None


async def _seed_media(db_session, tmp_path) -> tuple[Channel, MediaAsset, str]:
    channel = Channel(telegram_id=1224099327, title="MANU", channel_type="public_channel")
    db_session.add(channel)
    await db_session.flush()

    export = tmp_path / "export"
    (export / "photos").mkdir(parents=True)
    (export / "photos" / "a.jpg").write_bytes(b"jpeg-data")

    asset = MediaAsset(
        channel_id=channel.id,
        identity="1:photo:photos/a.jpg",
        telegram_message_id=1,
        kind="photo",
        source_path="photos/a.jpg",
        file_name="a.jpg",
        mime_type="image/jpeg",
        status="present",
    )
    db_session.add(asset)
    await db_session.commit()
    return channel, asset, str(export)


async def test_media_list_empty(api_client, overrides) -> None:
    resp = await api_client.get("/api/v1/media")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_ingest_rights_and_usage_flow(db_session, api_client, overrides, tmp_path) -> None:
    _, asset, export_root = await _seed_media(db_session, tmp_path)

    # Ингест
    resp = await api_client.post(
        f"/api/v1/media/{asset.id}/ingest", params={"export_root": export_root}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "copied"
    assert body["sha256"]
    assert body["local_path"]

    # Права не подтверждены → публикация запрещена
    resp = await api_client.post(f"/api/v1/media/{asset.id}/usage-check")
    assert resp.status_code == 200
    assert resp.json()["allowed"] is False

    # clear без лицензии → 422
    resp = await api_client.patch(
        f"/api/v1/media/{asset.id}/rights", json={"rights_status": "clear"}
    )
    assert resp.status_code == 422

    # clear с лицензией → разрешено
    resp = await api_client.patch(
        f"/api/v1/media/{asset.id}/rights",
        json={"rights_status": "clear", "license_name": "CC0"},
    )
    assert resp.status_code == 200
    resp = await api_client.post(f"/api/v1/media/{asset.id}/usage-check")
    assert resp.json()["allowed"] is True

    # blocked → запрещено
    resp = await api_client.patch(
        f"/api/v1/media/{asset.id}/rights", json={"rights_status": "blocked"}
    )
    assert resp.status_code == 200
    resp = await api_client.post(f"/api/v1/media/{asset.id}/usage-check")
    assert resp.json()["allowed"] is False


async def test_media_get_and_unknown(api_client, overrides, db_session, tmp_path) -> None:
    _, asset, _ = await _seed_media(db_session, tmp_path)

    resp = await api_client.get(f"/api/v1/media/{asset.id}")
    assert resp.status_code == 200
    assert resp.json()["id"] == str(asset.id)

    resp = await api_client.get(f"/api/v1/media/{uuid.uuid4()}")
    assert resp.status_code == 404

    resp = await api_client.post(f"/api/v1/media/{uuid.uuid4()}/usage-check")
    assert resp.status_code == 404


async def test_ingest_unknown_media(api_client, overrides) -> None:
    resp = await api_client.post(f"/api/v1/media/{uuid.uuid4()}/ingest")
    assert resp.status_code == 404


async def test_search_without_provider_503(api_client, overrides) -> None:
    resp = await api_client.post("/api/v1/media/search", json={"query": "капсульный гардероб"})
    assert resp.status_code == 503


async def test_generate_without_provider_503(api_client, overrides, db_session, tmp_path) -> None:
    channel, _, _ = await _seed_media(db_session, tmp_path)
    resp = await api_client.post(
        "/api/v1/media/generate",
        json={"channel_id": str(channel.id), "prompt": "капсула"},
    )
    assert resp.status_code == 503


async def test_search_with_fake_provider(api_client, overrides) -> None:
    overrides[get_image_search_provider] = lambda: FakeSearchProvider()
    resp = await api_client.post("/api/v1/media/search", json={"query": "гардероб", "limit": 5})
    assert resp.status_code == 200, resp.text
    results = resp.json()
    assert len(results) == 1
    assert results[0]["provider"] == "fake-search"
    assert results[0]["license_name"] == "CC0"


async def test_generate_with_fake_provider(db_session, api_client, overrides, tmp_path) -> None:
    channel, _, _ = await _seed_media(db_session, tmp_path)
    overrides[get_image_generation_provider] = lambda: FakeGenerationProvider()

    resp = await api_client.post(
        "/api/v1/media/generate",
        json={
            "channel_id": str(channel.id),
            "prompt": "осенняя капсула",
            "width": 512,
            "height": 512,
        },
    )
    assert resp.status_code == 201, resp.text
    asset = resp.json()
    assert asset["source_type"] == "generated"
    assert asset["provider"] == "fake-gen"
    assert asset["rights_status"] == "unclear"
    assert asset["local_path"]

    # Сгенерированное нельзя публиковать до подтверждения прав
    resp = await api_client.post(f"/api/v1/media/{asset['id']}/usage-check")
    assert resp.json()["allowed"] is False

    resp = await api_client.patch(
        f"/api/v1/media/{asset['id']}/rights", json={"rights_status": "owned"}
    )
    assert resp.status_code == 200
    resp = await api_client.post(f"/api/v1/media/{asset['id']}/usage-check")
    assert resp.json()["allowed"] is True


async def test_generate_unknown_channel(db_session, api_client, overrides) -> None:
    overrides[get_image_generation_provider] = lambda: FakeGenerationProvider()
    resp = await api_client.post(
        "/api/v1/media/generate",
        json={"channel_id": str(uuid.uuid4()), "prompt": "x"},
    )
    assert resp.status_code == 404
