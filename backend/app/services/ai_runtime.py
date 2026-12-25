"""Сборка AI-рантайма (Orchestrator) вне HTTP-зависимостей.

Один источник правил: API (`api/deps.py`), бот согласования и фоновые
сервисы собирают оркестратор одинаково — LLM из настроек БД → `.env`,
Hermes по `HERMES_ENABLED`.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.hermes.http_adapter import HttpHermesAdapter
from app.adapters.llm.base import LLMAdapter
from app.adapters.llm.openai_compatible import OpenAICompatibleAdapter
from app.adapters.llm.recording import RecordingLLMAdapter
from app.agents.orchestrator import Orchestrator
from app.core.config import get_settings


def prompts_dir() -> Path:
    """Каталог промптов ролей (<корень проекта>/prompts)."""
    settings = get_settings()
    if settings.prompts_dir:
        return Path(settings.prompts_dir)
    # app/services/ai_runtime.py → parents[3] == корень проекта
    return Path(__file__).resolve().parents[3] / "prompts"


def build_env_llm_adapter() -> RecordingLLMAdapter | None:
    """Прямой LLM-провайдер из `.env` (fallback, ADR-006)."""
    settings = get_settings()
    # Пару base_url/api_key нельзя собирать из разных провайдеров: иначе
    # ключ одного уходит на endpoint другого (реальный 401 от чужого API).
    if settings.anymodel_api_key:
        base_url = settings.anymodel_base_url
        api_key = settings.anymodel_api_key
        text_model = settings.anymodel_text_model or settings.llm_model_text
        embedding_model = settings.anymodel_embedding_model or settings.llm_model_embedding
    else:
        base_url = settings.llm_base_url
        api_key = settings.llm_api_key
        text_model = settings.llm_model_text
        embedding_model = settings.llm_model_embedding
    if not base_url or not api_key:
        return None
    inner = OpenAICompatibleAdapter(
        base_url,
        api_key,
        text_model=text_model,
        embedding_model=embedding_model,
        timeout=settings.llm_timeout_seconds,
        extra_body=settings.llm_extra_body,
    )
    return RecordingLLMAdapter(inner, purpose="unspecified")


async def resolve_llm_adapter(
    session: AsyncSession, env_llm: LLMAdapter | None = None
) -> LLMAdapter | None:
    """Адаптер по настройкам из БД, иначе — из окружения (§10)."""
    from app.services.model_configs import ModelConfigError, ModelConfigService

    service = ModelConfigService(session)
    try:
        text_chain = await service.resolve_chain("text")
        embed_chain = await service.resolve_chain("embeddings")
    except ModelConfigError:
        return env_llm

    text_config = text_chain.chain[0] if text_chain.chain else None
    embed_config = embed_chain.chain[0] if embed_chain.chain else None
    if text_config is None and embed_config is None:
        return env_llm

    primary = text_config or embed_config
    assert primary is not None
    try:
        api_key = (
            service.decrypt_key(primary.api_key_ciphertext)
            if primary.api_key_ciphertext
            else (get_settings().llm_api_key or get_settings().anymodel_api_key)
        )
    except ModelConfigError:
        return env_llm
    if not primary.base_url or not api_key:
        return env_llm

    inner = OpenAICompatibleAdapter(
        primary.base_url,
        api_key,
        text_model=text_config.model if text_config else primary.model,
        embedding_model=(
            embed_config.model
            if embed_config
            else (text_config.model if text_config else primary.model)
        ),
        timeout=primary.timeout_seconds,
        extra_body=get_settings().llm_extra_body,
    )
    return RecordingLLMAdapter(inner, purpose=primary.purpose)


def build_hermes_adapter() -> HttpHermesAdapter:
    """Hermes через документированный HTTP API server."""
    settings = get_settings()
    return HttpHermesAdapter(
        settings.hermes_base_url,
        api_key=settings.hermes_api_key,
        timeout=settings.hermes_task_timeout,
    )


def make_orchestrator(*, hermes: HttpHermesAdapter | None, llm: LLMAdapter | None) -> Orchestrator:
    settings = get_settings()
    return Orchestrator(
        hermes=hermes if settings.hermes_enabled else None,
        llm=llm,
        prompts_dir=prompts_dir(),
        hermes_timeout=settings.hermes_task_timeout,
        llm_temperature=settings.llm_temperature,
        llm_max_tokens=settings.llm_max_tokens,
    )


async def build_orchestrator(session: AsyncSession) -> Orchestrator:
    """Оркестратор по текущим настройкам БД/.env (для бота и сервисов)."""
    llm = await resolve_llm_adapter(session, build_env_llm_adapter())
    hermes = build_hermes_adapter()
    return make_orchestrator(hermes=hermes, llm=llm)


async def build_image_generation_provider(session: AsyncSession):
    """Провайдер генерации изображений из настроек БД → `.env` (None — не настроен)."""
    from app.adapters.media.anymodel import AnymodelImageAdapter
    from app.services.app_settings import AppSettingsService

    settings = await AppSettingsService(session).image_generation()
    if not settings.configured:
        return None
    return AnymodelImageAdapter(
        settings.base_url or "",
        settings.api_key or "",
        settings.model or "",
    )
