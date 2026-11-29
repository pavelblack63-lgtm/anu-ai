"""Тесты HTTP-адаптера Telegram Bot API (MockTransport)."""

from __future__ import annotations

import json

import httpx
import pytest

from app.adapters.errors import AdapterResponseError, AdapterUnavailable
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
