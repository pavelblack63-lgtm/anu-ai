"""Тесты run_async для Celery-задач: свой loop на задачу, без утечки пула."""

from __future__ import annotations

import asyncio

import pytest

from app.workers.tasks import run_async


def test_run_async_runs_coroutine() -> None:
    async def coro() -> int:
        await asyncio.sleep(0)
        return 42

    assert run_async(coro()) == 42


def test_run_async_sequential_calls_use_fresh_closed_loops() -> None:
    async def coro() -> asyncio.AbstractEventLoop:
        return asyncio.get_running_loop()

    first = run_async(coro())
    second = run_async(coro())
    assert first is not second
    assert not first.is_running()
    assert not second.is_running()


def test_run_async_propagates_task_error() -> None:
    async def boom() -> None:
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        run_async(boom())


def test_run_async_timeout_raises() -> None:
    async def slow() -> None:
        await asyncio.sleep(5)

    with pytest.raises(TimeoutError):
        run_async(slow(), timeout=0.05)


async def test_run_async_from_running_event_loop() -> None:
    async def coro() -> int:
        await asyncio.sleep(0)
        return 7

    assert run_async(coro()) == 7
