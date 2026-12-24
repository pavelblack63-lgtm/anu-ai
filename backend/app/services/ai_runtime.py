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
    from app.services.model_configs import env_llm_configuration

    base_url, api_key, text_model = env_llm_configuration("text")
    _, _, embedding_model = env_llm_configuration("embeddings")
    if not base_url or not api_key or not (text_model or embedding_model):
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
    session: AsyncSession, env_llm: LLMAdapter | None = None, *, purpose: str = "text"
) -> LLMAdapter | None:
    """Независимый адаптер назначения; не смешиваем параметры text/embeddings."""
    from app.services.model_configs import ModelConfigError, ModelConfigService

    service = ModelConfigService(session)
    try:
        resolved = await service.resolve_chain(purpose)
    except ModelConfigError:
        return None
    if not resolved.chain:
        if env_llm is not None and not hasattr(env_llm, "text_model"):
            # Внешний реализационный адаптер может не раскрывать имя модели.
            return env_llm
        return env_llm if resolved.has_key and resolved.model else None
    if not resolved.has_key or not resolved.base_url or not resolved.model:
        return None
    config = resolved.chain[0]
    try:
        api_key, _ = service._resolve_key(config)
    except ModelConfigError:
        return None
    if not api_key:
        return None
    inner = OpenAICompatibleAdapter(
        resolved.base_url,
        api_key,
        text_model=resolved.model if purpose == "text" else "",
        embedding_model=resolved.model if purpose == "embeddings" else "",
        timeout=config.timeout_seconds,
        extra_body=get_settings().llm_extra_body,
    )
    return RecordingLLMAdapter(inner, purpose=purpose)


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
