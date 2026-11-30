"""Тесты Pexels-адаптера: маппинг, права, ошибки провайдера (§6.3)."""

from __future__ import annotations

import httpx
import pytest

from app.adapters.errors import AdapterResponseError, AdapterTimeout, AdapterUnavailable
from app.adapters.media.pexels import PexelsImageSearchAdapter

PHOTO = {
    "id": 12345,
    "width": 4000,
    "height": 6000,
    "url": "https://www.pexels.com/photo/12345/",
    "photographer": "Иван Фотограф",
    "alt": "Пальто на модели",
    "src": {
        "original": "https://images.pexels.com/photos/12345/original.jpg",
        "large2x": "https://images.pexels.com/photos/12345/large2x.jpg",
        "medium": "https://images.pexels.com/photos/12345/medium.jpg",
    },
}


def _adapter(handler) -> PexelsImageSearchAdapter:
    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(
        transport=transport,
        base_url="https://api.pexels.com/v1",
        headers={"Authorization": "test-key"},
    )
    return PexelsImageSearchAdapter("test-key", client=client)


async def test_search_maps_photos_and_license():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"photos": [PHOTO], "total_results": 1})

    adapter = _adapter(handler)
    results = await adapter.search("пальто", limit=5, orientation="portrait")
    await adapter.aclose()

    assert len(results) == 1
    item = results[0]
    assert item.provider == "pexels"
    assert item.provider_id == "12345"
    assert item.source_url.endswith("original.jpg")
    assert item.thumbnail_url.endswith("medium.jpg")
    assert item.author == "Иван Фотограф"
    assert item.license_name == "Pexels License"
    assert item.license_url.startswith("https://www.pexels.com/license/")
    assert item.width == 4000 and item.height == 6000
    assert "query=" in seen["url"] and "per_page=5" in seen["url"]
    assert "orientation=portrait" in seen["url"]
    assert seen["auth"] == "test-key"


async def test_invalid_key_raises_response_error():
    adapter = _adapter(lambda request: httpx.Response(401, json={"error": "no"}))
    with pytest.raises(AdapterResponseError, match="отклонил ключ"):
        await adapter.search("пальто")
    await adapter.aclose()


async def test_rate_limit_reported():
    adapter = _adapter(lambda request: httpx.Response(429))
    with pytest.raises(AdapterResponseError, match="лимит"):
        await adapter.search("пальто")
    await adapter.aclose()


async def test_timeout_mapped():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    adapter = _adapter(handler)
    with pytest.raises(AdapterTimeout):
        await adapter.search("пальто")
    await adapter.aclose()


async def test_bad_orientation_rejected_without_request():
    adapter = _adapter(lambda request: httpx.Response(200, json={"photos": []}))
    with pytest.raises(AdapterResponseError, match="ориентация"):
        await adapter.search("пальто", orientation="diagonal")
    await adapter.aclose()


async def test_empty_query_rejected():
    adapter = _adapter(lambda request: httpx.Response(200, json={"photos": []}))
    with pytest.raises(AdapterResponseError, match="Пустой"):
        await adapter.search("   ")
    await adapter.aclose()


def test_missing_key_raises_unavailable():
    with pytest.raises(AdapterUnavailable):
        PexelsImageSearchAdapter("")


async def test_unexpected_payload_reported():
    adapter = _adapter(lambda request: httpx.Response(200, json={"items": []}))
    with pytest.raises(AdapterResponseError, match="photos"):
        await adapter.search("пальто")
    await adapter.aclose()
