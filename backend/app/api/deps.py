"""FastAPI-зависимости для внешних адаптеров.

Адаптеры создаются лениво и кэшируются. В тестах подменяются через
`app.dependency_overrides`, поэтому живые ключи не нужны.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.hermes.http_adapter import HttpHermesAdapter
from app.adapters.llm.base import LLMAdapter
from app.adapters.llm.openai_compatible import OpenAICompatibleAdapter
from app.adapters.llm.recording import RecordingLLMAdapter
from app.adapters.media.anymodel import AnymodelImageAdapter
from app.adapters.media.base import ImageGenerationProvider, ImageSearchProvider
from app.adapters.media.pexels import PexelsImageSearchAdapter
from app.adapters.storage.local import LocalStorageAdapter
from app.adapters.telegram.http_bot import HttpTelegramBot
from app.adapters.telegram.http_publisher import HttpTelegramPublisher
from app.agents.orchestrator import Orchestrator
from app.core import token_revocation
from app.core.config import get_settings
from app.core.security import (
    SecurityConfigError,
    TokenError,
    decode_access_token_claims,
)
from app.db.session import get_session
from app.domain.models import User
from app.services.auth import get_user_roles


@lru_cache(maxsize=1)
def get_hermes_adapter() -> HttpHermesAdapter:
    """Hermes через документированный HTTP API server."""
    settings = get_settings()
    return HttpHermesAdapter(
        settings.hermes_base_url,
        api_key=settings.hermes_api_key,
        timeout=settings.hermes_task_timeout,
    )


@lru_cache(maxsize=1)
def get_hermes_health_adapter() -> HttpHermesAdapter:
    """Короткий таймаут для health-проб (не блокирует мониторинг)."""
    settings = get_settings()
    return HttpHermesAdapter(
        settings.hermes_base_url,
        api_key=settings.hermes_api_key,
        timeout=3.0,
    )


@lru_cache(maxsize=1)
def get_llm_adapter() -> OpenAICompatibleAdapter | None:
    """Прямой LLM-провайдер (fallback, ADR-006).

    Если настроены AnyModel ключи и базовый URL, использует их как единственный
    провайдер для текста/эмбеддингов; иначе — стандартные llm_base_url/llm_api_key.
    """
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
    # Журнал вызовов и расчёт затрат (§10): назначение уточняется по конфигу модели
    return RecordingLLMAdapter(inner, purpose="unspecified")


def get_prompts_dir() -> Path:
    """Каталог промптов ролей (<корень проекта>/prompts)."""
    settings = get_settings()
    if settings.prompts_dir:
        return Path(settings.prompts_dir)
    # backend/app/api/deps.py → parents[3] == корень проекта
    return Path(__file__).resolve().parents[3] / "prompts"


def get_media_root() -> Path:
    """Корень локального хранилища медиа."""
    settings = get_settings()
    if settings.media_root:
        return Path(settings.media_root)
    return Path(__file__).resolve().parents[3] / "data" / "media"


@lru_cache(maxsize=1)
def get_storage_adapter() -> LocalStorageAdapter:
    """Локальное хранилище медиа с проверкой размера и MIME."""
    settings = get_settings()
    allowed = {item.strip() for item in settings.media_allowed_mime.split(",")}
    return LocalStorageAdapter(
        get_media_root(),
        max_bytes=settings.media_max_file_bytes,
        allowed_mime=allowed,
    )


async def get_image_search_provider(
    session: AsyncSession = Depends(get_session),
) -> ImageSearchProvider | None:
    """Провайдер поиска изображений: настройки из БД → `.env`.

    Нет ключа — None, эндпоинт отвечает 503 (без демо-картинок).
    """
    from app.services.app_settings import AppSettingsService

    settings = await AppSettingsService(session).image_search()
    if not settings.configured:
        return None
    if settings.provider == "pexels":
        return PexelsImageSearchAdapter(settings.api_key or "")
    return None


async def get_image_generation_provider(
    session: AsyncSession = Depends(get_session),
) -> ImageGenerationProvider | None:
    """Провайдер генерации изображений: настройки из БД → `.env`."""
    from app.services.app_settings import AppSettingsService

    settings = await AppSettingsService(session).image_generation()
    if not settings.configured:
        return None
    return AnymodelImageAdapter(
        settings.base_url or "",
        settings.api_key or "",
        settings.model or "",
    )


# Адаптеры кешируются по токену: смена токена в UI даёт новый клиент,
# а старые закрываются в close_adapters (иначе утечка соединений).
_TELEGRAM_BOTS: dict[str, HttpTelegramBot] = {}
_TELEGRAM_PUBLISHERS: dict[str, HttpTelegramPublisher] = {}


async def get_telegram_bot_adapter(
    session: AsyncSession = Depends(get_session),
) -> HttpTelegramBot | None:
    """Telegram Approval Bot. Токен из настроек UI → `.env`; без него 503."""
    from app.services.app_settings import AppSettingsService

    resolved = await AppSettingsService(session).telegram()
    if not get_settings().telegram_bot_enabled or not resolved.bot_token:
        return None
    adapter = _TELEGRAM_BOTS.get(resolved.bot_token)
    if adapter is None:
        adapter = HttpTelegramBot(resolved.bot_token)
        _TELEGRAM_BOTS[resolved.bot_token] = adapter
    return adapter


async def get_telegram_publisher(
    session: AsyncSession = Depends(get_session),
) -> HttpTelegramPublisher | None:
    """Публикатор в канал: токен и канал из настроек UI → `.env`; иначе 503."""
    from app.services.app_settings import AppSettingsService

    resolved = await AppSettingsService(session).publishing()
    if not resolved.ready or not resolved.token:
        return None
    adapter = _TELEGRAM_PUBLISHERS.get(resolved.token)
    if adapter is None:
        adapter = HttpTelegramPublisher(resolved.token)
        _TELEGRAM_PUBLISHERS[resolved.token] = adapter
    return adapter


async def close_adapters() -> None:
    """Закрыть HTTP-клиенты адаптеров при остановке приложения."""
    hermes = get_hermes_adapter()
    await hermes.aclose()
    get_hermes_adapter.cache_clear()

    hermes_health = get_hermes_health_adapter()
    await hermes_health.aclose()
    get_hermes_health_adapter.cache_clear()

    llm = get_llm_adapter()
    if llm is not None:
        await llm.aclose()
    get_llm_adapter.cache_clear()

    for bot in list(_TELEGRAM_BOTS.values()):
        await bot.aclose()
    _TELEGRAM_BOTS.clear()

    for publisher in list(_TELEGRAM_PUBLISHERS.values()):
        await publisher.aclose()
    _TELEGRAM_PUBLISHERS.clear()

    image_gen = get_image_generation_provider()
    if image_gen is not None:
        await image_gen.aclose()


async def get_llm_adapter_current(
    session: AsyncSession = Depends(get_session),
    env_llm: LLMAdapter | None = Depends(get_llm_adapter),
) -> LLMAdapter | None:
    """Адаптер по настройкам из БД, иначе — из окружения (§10).

    Текстовое назначение берётся из `text`, эмбеддинги — из `embeddings`.
    Если в БД ничего не настроено, возвращается `env_llm` без изменений,
    поэтому `.env`-конфигурация продолжает работать как раньше.
    """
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


def get_orchestrator(
    hermes: HttpHermesAdapter | None = Depends(get_hermes_adapter),
    llm: LLMAdapter | None = Depends(get_llm_adapter_current),
) -> Orchestrator:
    """Собирает Orchestrator из текущих адаптеров и настроек."""
    settings = get_settings()
    return Orchestrator(
        hermes=hermes if settings.hermes_enabled else None,
        llm=llm,
        prompts_dir=get_prompts_dir(),
        hermes_timeout=settings.hermes_task_timeout,
        llm_temperature=settings.llm_temperature,
        llm_max_tokens=settings.llm_max_tokens,
    )


# =====================================================================
# Аутентификация и RBAC (Этап 2)
# =====================================================================

_bearer = HTTPBearer(auto_error=False)

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Требуется аутентификация",
    headers={"WWW-Authenticate": "Bearer"},
)


async def _resolve_user(
    credentials: HTTPAuthorizationCredentials | None,
    session: AsyncSession,
) -> User:
    settings = get_settings()
    if credentials is None:
        raise _UNAUTHORIZED
    if not settings.jwt_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JWT_SECRET не настроен",
        )
    try:
        claims = decode_access_token_claims(
            credentials.credentials,
            secret=settings.jwt_secret,
            algorithm=settings.jwt_algorithm,
        )
    except (TokenError, SecurityConfigError) as exc:
        raise _UNAUTHORIZED from exc

    # Отозванный (logout) токен недействителен до истечения срока (Этап 7)
    if claims.jti and await token_revocation.get_token_revocation().is_revoked(claims.jti):
        raise _UNAUTHORIZED

    user = await session.scalar(select(User).where(User.id == claims.user_id))
    if user is None or not user.is_active:
        raise _UNAUTHORIZED
    return user


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
) -> User:
    """Всегда требует валидный токен (для /auth/me, /users, /audit)."""
    return await _resolve_user(credentials, session)


async def require_auth(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
) -> User | None:
    """Глобальный guard: включается только при AUTH_REQUIRED=true."""
    if not get_settings().auth_required:
        return None
    return await _resolve_user(credentials, session)


async def require_owner(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> User:
    """OWNER-only. Согласование публикаций доступно только владельцу (§6.10)."""
    roles = await get_user_roles(session, user.id)
    if "OWNER" not in roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Требуется роль OWNER",
        )
    return user


async def require_editor(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> User:
    """OWNER или EDITOR."""
    roles = set(await get_user_roles(session, user.id))
    if not roles & {"OWNER", "EDITOR"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Требуется роль OWNER или EDITOR",
        )
    return user
