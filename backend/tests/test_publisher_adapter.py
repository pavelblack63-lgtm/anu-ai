"""Тесты HTTP-публикатора Telegram (MockTransport)."""

from __future__ import annotations

import json

import httpx
import pytest

from app.adapters.errors import (
    AdapterResponseError,
    AdapterTimeout,
    AdapterUncertain,
)
from app.adapters.telegram.http_publisher import HttpTelegramPublisher

TOKEN = "987654:PUBLISH-SECRET"


def _handler(calls: list[httpx.Request], mode: str = "ok"):
    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if mode == "timeout":
            raise httpx.ConnectTimeout("slow")
        if mode == "server":
            return httpx.Response(500, json={"ok": False})
        if mode == "client":
            return httpx.Response(400, json={"ok": False, "description": "Bad Request"})
        if mode == "missing_message_id":
            return httpx.Response(200, json={"ok": True, "result": {"ok": True}})
        if mode == "empty_album":
            return httpx.Response(200, json={"ok": True, "result": []})
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "sendMediaGroup":
            return httpx.Response(200, json={"ok": True, "result": [{"message_id": 13}]})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 12}})

    return handler


async def _publisher(calls, mode: str = "ok") -> tuple[HttpTelegramPublisher, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler(calls, mode)))
    return HttpTelegramPublisher(TOKEN, client=client), client


async def test_send_text_with_entities(tmp_path) -> None:
    calls: list[httpx.Request] = []
    publisher, client = await _publisher(calls)
    result = await publisher.publish_post(
        channel="@test",
        text="Привет",
        entities=[{"type": "bold", "offset": 0, "length": 6}],
        media_paths=[],
    )
    assert result.message_id == 12
    body = json.loads(calls[0].content)
    assert body["chat_id"] == "@test"
    assert body["entities"][0]["type"] == "bold"
    assert TOKEN in str(calls[0].url)
    await client.aclose()


async def test_send_photo_multipart(tmp_path) -> None:
    photo = tmp_path / "a.png"
    photo.write_bytes(b"png-bytes")
    calls: list[httpx.Request] = []
    publisher, client = await _publisher(calls)
    result = await publisher.publish_post(
        channel="@test",
        text="Подпись",
        entities=None,
        media_paths=[photo],
    )
    assert result.message_id == 12
    body = calls[0].content
    assert b'name="photo"' in body
    assert b'name="caption"' in body
    assert b"png-bytes" in body
    await client.aclose()


async def test_send_album_multipart(tmp_path) -> None:
    first = tmp_path / "a.png"
    second = tmp_path / "b.png"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    calls: list[httpx.Request] = []
    publisher, client = await _publisher(calls)
    result = await publisher.publish_post(
        channel="@test",
        text="Альбом",
        entities=None,
        media_paths=[first, second],
    )
    assert result.message_id == 13
    body = calls[0].content
    assert b"attach://file0" in body
    assert b"attach://file1" in body
    assert b'name="file0"' in body
    assert b'name="file1"' in body
    await client.aclose()


async def test_text_limits_and_empty(tmp_path) -> None:
    calls: list[httpx.Request] = []
    publisher, client = await _publisher(calls)
    with pytest.raises(AdapterResponseError):
        await publisher.publish_post(channel="@test", text="", entities=None, media_paths=[])
    with pytest.raises(AdapterResponseError):
        await publisher.publish_post(
            channel="@test", text="x" * 5000, entities=None, media_paths=[]
        )
    photo = tmp_path / "a.png"
    photo.write_bytes(b"x")
    with pytest.raises(AdapterResponseError):
        await publisher.publish_post(
            channel="@test",
            text="x" * 1100,
            entities=None,
            media_paths=[photo],
        )
    await client.aclose()


async def test_server_error_is_uncertain_and_token_not_leaked() -> None:
    calls: list[httpx.Request] = []
    publisher, client = await _publisher(calls, "server")
    with pytest.raises(AdapterUncertain) as exc_info:
        await publisher.publish_post(channel="@test", text="x", entities=None, media_paths=[])
    assert TOKEN not in str(exc_info.value)
    await client.aclose()


async def test_client_error_is_definite() -> None:
    calls: list[httpx.Request] = []
    publisher, client = await _publisher(calls, "client")
    with pytest.raises(AdapterResponseError) as exc_info:
        await publisher.publish_post(channel="@test", text="x", entities=None, media_paths=[])
    assert TOKEN not in str(exc_info.value)
    await client.aclose()


async def test_timeout_is_timeout() -> None:
    calls: list[httpx.Request] = []
    publisher, client = await _publisher(calls, "timeout")
    with pytest.raises(AdapterTimeout):
        await publisher.publish_post(channel="@test", text="x", entities=None, media_paths=[])
    await client.aclose()


async def test_success_without_message_id_is_uncertain() -> None:
    calls: list[httpx.Request] = []
    publisher, client = await _publisher(calls, "missing_message_id")
    with pytest.raises(AdapterUncertain, match="неизвестен"):
        await publisher.publish_post(channel="@test", text="x", entities=None, media_paths=[])
    await client.aclose()


async def test_empty_album_success_response_is_uncertain(tmp_path) -> None:
    first = tmp_path / "a.png"
    second = tmp_path / "b.png"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    calls: list[httpx.Request] = []
    publisher, client = await _publisher(calls, "empty_album")
    with pytest.raises(AdapterUncertain, match="неизвестен"):
        await publisher.publish_post(
            channel="@test", text="альбом", entities=None, media_paths=[first, second]
        )
    await client.aclose()
