"""Тест согласованности пары base_url/api_key в get_llm_adapter (§10, ADR-006)."""

from __future__ import annotations

import pytest

from app.api.deps import get_llm_adapter
from app.core.config import get_settings


@pytest.fixture(autouse=True)
def _flush_cache():
    get_llm_adapter.cache_clear()
    yield
    get_llm_adapter.cache_clear()


def _prepare(monkeypatch, **values):
    settings = get_settings()
    defaults = {
        "anymodel_api_key": "",
        "anymodel_base_url": "https://anymodel.org/v1",
        "anymodel_text_model": "",
        "anymodel_embedding_model": "",
        "llm_base_url": "",
        "llm_api_key": "",
        "llm_model_text": "",
        "llm_model_embedding": "",
    }
    for key, value in {**defaults, **values}.items():
        monkeypatch.setattr(settings, key, value)
    return settings


def test_llm_key_never_sent_to_anymodel_endpoint(monkeypatch):
    """Ключ llm_* не должен уходить на anymodel_base_url по умолчанию."""
    _prepare(
        monkeypatch,
        llm_base_url="http://127.0.0.1:8799/v1",
        llm_api_key="stub-key",
        llm_model_text="stub-model",
    )
    adapter = get_llm_adapter()
    assert adapter is not None
    assert adapter.base_url == "http://127.0.0.1:8799/v1"
    assert adapter.text_model == "stub-model"


def test_anymodel_pair_wins_when_its_key_set(monkeypatch):
    _prepare(
        monkeypatch,
        anymodel_api_key="anymodel-key",
        anymodel_base_url="https://anymodel.test/v1",
        anymodel_text_model="anymodel-model",
        llm_base_url="http://127.0.0.1:8799/v1",
        llm_api_key="stub-key",
    )
    adapter = get_llm_adapter()
    assert adapter is not None
    assert adapter.base_url == "https://anymodel.test/v1"
    assert adapter.text_model == "anymodel-model"


def test_no_adapter_without_key(monkeypatch):
    _prepare(monkeypatch, llm_base_url="http://127.0.0.1:8799/v1")
    assert get_llm_adapter() is None
