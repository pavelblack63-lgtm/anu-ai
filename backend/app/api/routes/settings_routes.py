"""Настройки: публичные флаги и AI-провайдеры, редактируемые из UI (§9).

Секреты никогда не возвращаются: только подсказка `…1234` и флаг «задан».
Запись доступна только OWNER. Порядок разрешения настроек: БД → `.env`.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError
from app.adapters.media.pexels import PexelsImageSearchAdapter
from app.adapters.telegram.http_bot import HttpTelegramBot
from app.api.deps import require_auth, require_owner
from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import User
from app.schemas.auth import PublicSettingsOut
from app.schemas.settings_providers import (
    ImageGenerationStatusOut,
    ImageGenerationUpdateIn,
    ImageSearchStatusOut,
    ImageSearchUpdateIn,
    LlmStatusOut,
    ProvidersStatusOut,
    ProviderTestOut,
    PublishingSettingsOut,
    PublishingUpdateIn,
    TelegramSettingsOut,
    TelegramUpdateIn,
)
from app.services.ai_runtime import codex_configured
from app.services.app_settings import (
    IMAGE_SEARCH_PROVIDERS,
    KEY_TG_BOT_USERNAME,
    AppSettingsError,
    AppSettingsService,
)
from app.services.model_configs import PURPOSES, ModelConfigError, ModelConfigService

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get(
    "/public",
    response_model=PublicSettingsOut,
    summary="Безопасные флаги конфигурации",
)
async def public_settings(
    session: AsyncSession = Depends(get_session),
) -> PublicSettingsOut:
    settings = get_settings()
    provider_settings = AppSettingsService(session)

    # LLM: конфиг из БД тоже считается настройкой (§10)
    llm_db = False
    try:
        resolution = await ModelConfigService(session).resolve_chain("text")
        llm_db = resolution.source == "database" or bool(resolution.chain)
    except ModelConfigError:
        llm_db = False

    search = await provider_settings.image_search()
    generation = await provider_settings.image_generation()
    # Единый источник: БД → .env (как в publishing/deps/worker)
    telegram = await provider_settings.telegram()
    publishing = await provider_settings.publishing()

    return PublicSettingsOut(
        environment=settings.environment,
        auth_required=settings.auth_required,
        codex_configured=codex_configured(),
        llm_configured=llm_db or bool(settings.llm_base_url and settings.llm_api_key),
        image_search_configured=search.configured,
        image_generation_configured=generation.configured,
        telegram_bot_configured=bool(settings.telegram_bot_enabled and telegram.bot_token),
        publishing_configured=publishing.ready,
    )


async def _llm_status(session: AsyncSession) -> LlmStatusOut:
    service = ModelConfigService(session)
    purposes: dict[str, str] = {}
    configured = False
    for purpose in PURPOSES:
        try:
            resolution = await service.resolve_chain(purpose)
        except ModelConfigError:
            purposes[purpose] = "none"
            continue
        source = "database" if resolution.chain else resolution.source
        purposes[purpose] = source
        if purpose in {"primary", "text"} and source != "none":
            configured = True

    top = purposes.get("text") or purposes.get("primary") or "none"
    source = "database" if "database" in purposes.values() else top
    return LlmStatusOut(configured=configured, source=source, purposes=purposes)


@router.get(
    "/providers",
    response_model=ProvidersStatusOut,
    summary="Состояние AI-провайдеров (без секретов)",
)
async def providers_status(
    _: User = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> ProvidersStatusOut:
    service = AppSettingsService(session)
    search = await service.image_search()
    generation = await service.image_generation()
    return ProvidersStatusOut(
        image_search=ImageSearchStatusOut(
            configured=search.configured,
            provider=search.provider,
            provider_label=IMAGE_SEARCH_PROVIDERS.get(search.provider or ""),
            api_key_hint=search.api_key_hint,
            source=search.source,
        ),
        image_generation=ImageGenerationStatusOut(
            configured=generation.configured,
            provider=generation.provider,
            base_url=generation.base_url,
            model=generation.model,
            api_key_hint=generation.api_key_hint,
            source=generation.source,
        ),
        llm=await _llm_status(session),
        available_image_search_providers=IMAGE_SEARCH_PROVIDERS,
    )


def _settings_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.put(
    "/providers/image-search",
    response_model=ImageSearchStatusOut,
    summary="Сохранить провайдера поиска изображений (OWNER)",
)
async def save_image_search(
    payload: ImageSearchUpdateIn,
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> ImageSearchStatusOut:
    service = AppSettingsService(session)
    try:
        await service.save_image_search(provider=payload.provider, api_key=payload.api_key)
    except AppSettingsError as exc:
        raise _settings_error(exc) from exc
    await session.commit()

    search = await service.image_search()
    return ImageSearchStatusOut(
        configured=search.configured,
        provider=search.provider,
        provider_label=IMAGE_SEARCH_PROVIDERS.get(search.provider or ""),
        api_key_hint=search.api_key_hint,
        source=search.source,
    )


@router.put(
    "/providers/image-generation",
    response_model=ImageGenerationStatusOut,
    summary="Сохранить провайдера генерации изображений (OWNER)",
)
async def save_image_generation(
    payload: ImageGenerationUpdateIn,
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> ImageGenerationStatusOut:
    service = AppSettingsService(session)
    try:
        await service.save_image_generation(
            base_url=payload.base_url, model=payload.model, api_key=payload.api_key
        )
    except AppSettingsError as exc:
        raise _settings_error(exc) from exc
    await session.commit()

    generation = await service.image_generation()
    return ImageGenerationStatusOut(
        configured=generation.configured,
        provider=generation.provider,
        base_url=generation.base_url,
        model=generation.model,
        api_key_hint=generation.api_key_hint,
        source=generation.source,
    )


@router.post(
    "/providers/image-search/test",
    response_model=ProviderTestOut,
    summary="Проверить ключ поиска изображений живым запросом (OWNER)",
)
async def test_image_search(
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> ProviderTestOut:
    service = AppSettingsService(session)
    search = await service.image_search()
    if not search.configured:
        return ProviderTestOut(
            ok=False,
            detail="Поиск изображений не настроен: сохраните провайдера и API-ключ",
        )
    if search.provider != "pexels":
        return ProviderTestOut(
            ok=False, detail=f"Проверка для провайдера {search.provider} не реализована"
        )

    adapter = PexelsImageSearchAdapter(search.api_key or "")
    started = time.perf_counter()
    try:
        results = await adapter.search("fashion", limit=3)
    except AdapterError as exc:
        return ProviderTestOut(
            ok=False, detail=str(exc), latency_ms=int((time.perf_counter() - started) * 1000)
        )
    finally:
        await adapter.aclose()

    latency = int((time.perf_counter() - started) * 1000)
    return ProviderTestOut(
        ok=True,
        detail=f"Pexels ответил за {latency} мс, найдено {len(results)} изображений",
        status_code=200,
        latency_ms=latency,
        results=len(results),
    )


def _telegram_out(resolved) -> TelegramSettingsOut:
    return TelegramSettingsOut(
        configured=resolved.configured,
        bot_token_hint=resolved.bot_token_hint,
        bot_username=resolved.bot_username,
        owner_user_id=resolved.owner_user_id,
        owner_configured=resolved.owner_configured,
        dashboard_url=resolved.dashboard_url,
        source=resolved.source,
    )


@router.put(
    "/telegram",
    response_model=TelegramSettingsOut,
    summary="Сохранить настройки бота согласования (OWNER)",
)
async def save_telegram_settings(
    payload: TelegramUpdateIn,
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> TelegramSettingsOut:
    service = AppSettingsService(session)
    try:
        await service.save_telegram(
            bot_token=payload.bot_token,
            owner_user_id=payload.owner_user_id,
            dashboard_url=payload.dashboard_url,
            bot_username=payload.bot_username,
        )
    except AppSettingsError as exc:
        raise _settings_error(exc) from exc
    await session.commit()
    return _telegram_out(await service.telegram())


@router.post(
    "/telegram/test",
    response_model=ProviderTestOut,
    summary="Проверить токен бота живым запросом getMe (OWNER)",
)
async def test_telegram(
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> ProviderTestOut:
    service = AppSettingsService(session)
    resolved = await service.telegram()
    if not resolved.bot_token:
        return ProviderTestOut(
            ok=False, detail="Токен бота не задан — вставьте токен из @BotFather и сохраните"
        )

    adapter = HttpTelegramBot(resolved.bot_token)
    started = time.perf_counter()
    try:
        data = await adapter.get_me()
    except AdapterError as exc:
        return ProviderTestOut(
            ok=False, detail=str(exc), latency_ms=int((time.perf_counter() - started) * 1000)
        )
    finally:
        await adapter.aclose()

    latency = int((time.perf_counter() - started) * 1000)
    username = data.get("username")
    # Подхватываем @username, чтобы карточка показывала бота по имени
    if username and not resolved.bot_username:
        await service.set_value(KEY_TG_BOT_USERNAME, username)
        await session.commit()

    return ProviderTestOut(
        ok=True,
        detail=f"Бот @{username} (id {data.get('id')}) ответил за {latency} мс",
        status_code=200,
        latency_ms=latency,
    )


@router.put(
    "/publishing",
    response_model=PublishingSettingsOut,
    summary="Сохранить токен и канал публикации (OWNER)",
)
async def save_publishing_settings(
    payload: PublishingUpdateIn,
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> PublishingSettingsOut:
    service = AppSettingsService(session)
    try:
        await service.save_publishing(token=payload.token, channel=payload.channel)
    except AppSettingsError as exc:
        raise _settings_error(exc) from exc
    await session.commit()

    resolved = await service.publishing()
    return PublishingSettingsOut(
        configured=resolved.configured,
        token_hint=resolved.token_hint,
        channel=resolved.channel,
        source=resolved.source,
    )


@router.post(
    "/publishing/test",
    response_model=ProviderTestOut,
    summary="Проверить токен и доступ к каналу (OWNER)",
)
async def test_publishing(
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> ProviderTestOut:
    resolved = await AppSettingsService(session).publishing()
    if not resolved.token:
        return ProviderTestOut(ok=False, detail="Токен публикации не задан")
    if not resolved.channel:
        return ProviderTestOut(ok=False, detail="Канал публикации не задан")

    adapter = HttpTelegramBot(resolved.token)
    started = time.perf_counter()
    try:
        me = await adapter.get_me()
        chat = await adapter.get_chat(resolved.channel)
    except AdapterError as exc:
        return ProviderTestOut(
            ok=False, detail=str(exc), latency_ms=int((time.perf_counter() - started) * 1000)
        )
    finally:
        await adapter.aclose()

    latency = int((time.perf_counter() - started) * 1000)
    title = chat.get("title") or chat.get("username") or resolved.channel
    return ProviderTestOut(
        ok=True,
        detail=(
            f"Бот @{me.get('username')} видит «{title}» "
            f"({chat.get('type', 'канал')}) — {latency} мс"
        ),
        status_code=200,
        latency_ms=latency,
    )
