"""Тесты HTTP-адаптера Telegram Bot API (MockTransport)."""

from __future__ import annotations

import json

import httpx
import pytest

from app.adapters.errors import AdapterResponseError, AdapterUnavailable, AdapterUncertain
from app.adapters.telegram.http_bot import HttpTelegramBot

TOKEN = "123456:SECRET-TOKEN"


def _handler(calls: list[httpx.Request], *, fail: bool = False):
    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        method = request.url.path.rsplit("/", 1)[-1]
        if fail:
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        results = {
            "getMe": {"id": 42, "username": "manu_bot", "first_name": "MANU"},
            "sendMessage": {"message_id": 101, "text": "ok"},
            "editMessageText": {"message_id": 101, "text": "edited"},
            "editMessageCaption": {"message_id": 101, "caption": "edited"},
            "sendPhoto": {"message_id": 201, "photo": []},
            "sendMediaGroup": [{"message_id": 301}, {"message_id": 302}],
            "answerCallbackQuery": True,
            "setWebhook": True,
        }
        return httpx.Response(200, json={"ok": True, "result": results.get(method, True)})

    return handler


async def test_bot_methods_and_payloads() -> None:
    calls: list[httpx.Request] = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler(calls)))
    bot = HttpTelegramBot(TOKEN, client=client)

    me = await bot.get_me()
    assert me["username"] == "manu_bot"

    await bot.send_message(
        555,
        "Текст",
        reply_markup={"inline_keyboard": [[{"text": "OK", "callback_data": "a:b"}]]},
    )
    await bot.edit_message_text(555, 101, "Новый текст", reply_markup={"inline_keyboard": []})
    await bot.answer_callback_query("cb-1", text="Готово")
    assert await bot.set_webhook("https://example.test/hook", secret_token="sec") is True

    # Токен передаётся в пути, но не в теле
    assert all(TOKEN in str(call.url) for call in calls)
    send = next(c for c in calls if c.url.path.endswith("/sendMessage"))
    body = json.loads(send.content)
    assert body["chat_id"] == 555
    assert body["parse_mode"] == "HTML"
    assert body["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "a:b"

    hook = next(c for c in calls if c.url.path.endswith("/setWebhook"))
    assert json.loads(hook.content)["secret_token"] == "sec"
    await client.aclose()


async def test_bot_errors_do_not_leak_token() -> None:
    calls: list[httpx.Request] = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler(calls, fail=True)))
    bot = HttpTelegramBot(TOKEN, client=client)

    with pytest.raises(AdapterResponseError) as exc_info:
        await bot.send_message(555, "x")
    assert TOKEN not in str(exc_info.value)
    assert "Unauthorized" not in str(exc_info.value)  # и тело не раскрываем
    await client.aclose()


async def test_bot_requires_token() -> None:
    with pytest.raises(AdapterUnavailable):
        HttpTelegramBot("")


async def test_send_photo_multipart_and_missing_file(tmp_path) -> None:
    calls: list[httpx.Request] = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler(calls)))
    bot = HttpTelegramBot(TOKEN, client=client)
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0jpeg")

    result = await bot.send_photo(
        555,
        photo,
        caption="Подпись",
        reply_markup={"inline_keyboard": []},
    )
    assert result["message_id"] == 201
    request = next(c for c in calls if c.url.path.endswith("/sendPhoto"))
    assert request.headers["content-type"].startswith("multipart/form-data")
    body = request.content
    assert b'name="photo"' in body
    assert b'name="caption"' in body
    assert "Подпись".encode() in body
    assert b'name="reply_markup"' in body

    with pytest.raises(AdapterResponseError):
        await bot.send_photo(555, tmp_path / "missing.jpg", caption="x")
    await client.aclose()


async def test_send_media_group_and_edit_caption(tmp_path) -> None:
    calls: list[httpx.Request] = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler(calls)))
    bot = HttpTelegramBot(TOKEN, client=client)
    first = tmp_path / "a.jpg"
    second = tmp_path / "b.jpg"
    first.write_bytes(b"\xff\xd8\xff\xe0a")
    second.write_bytes(b"\xff\xd8\xff\xe0b")

    album = await bot.send_media_group(555, [first, second], caption="Альбом")
    assert [item["message_id"] for item in album] == [301, 302]
    request = next(c for c in calls if c.url.path.endswith("/sendMediaGroup"))
    body = request.content
    assert b'name="media"' in body
    assert b"attach://file0" in body and b"attach://file1" in body
    assert b'"parse_mode": "HTML"' in body
    assert b'name="file0"' in body and b'name="file1"' in body

    edited = await bot.edit_message_caption(
        555, 302, caption="Итог", reply_markup={"inline_keyboard": []}
    )
    assert edited["message_id"] == 101
    edit = next(c for c in calls if c.url.path.endswith("/editMessageCaption"))
    payload = json.loads(edit.content)
    assert payload["caption"] == "Итог"
    assert payload["parse_mode"] == "HTML"
    await client.aclose()


@pytest.mark.parametrize("method", ["sendMessage", "sendPhoto", "sendMediaGroup"])
@pytest.mark.parametrize("failure", ["timeout", "bad_json", "http_500"])
async def test_uncertain_delivery_is_never_classified_as_retryable(method, failure, tmp_path):
    async def handler(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("no response", request=request)
        if failure == "bad_json":
            return httpx.Response(200, content=b"not-json")
        return httpx.Response(503)

    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"jpeg")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        bot = HttpTelegramBot(TOKEN, client=client)
        with pytest.raises(AdapterUncertain):
            if method == "sendMessage":
                await bot.send_message(555, "test")
            elif method == "sendPhoto":
                await bot.send_photo(555, photo)
            else:
                await bot.send_media_group(555, [photo, photo])
