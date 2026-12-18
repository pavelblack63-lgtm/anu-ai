"""Медиатека: ингест, права, поиск и генерация изображений (§6.7)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.errors import AdapterError, MediaValidationError
from app.adapters.media.base import ImageGenerationProvider, ImageSearchProvider
from app.adapters.storage.local import LocalStorageAdapter
from app.api.deps import (
    get_image_generation_provider,
    get_image_search_provider,
    get_storage_adapter,
)
from app.api.http_errors import adapter_error_to_http
from app.api.rate_limit import rate_limit_ai
from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import Channel, MediaAsset
from app.schemas.media import (
    MediaGenerateRequest,
    MediaItemOut,
    MediaRightsUpdate,
    MediaSearchRequest,
    MediaSearchResultOut,
    MediaUsageDecisionOut,
)
from app.services.media_library import MediaLibraryService

router = APIRouter(prefix="/media", tags=["media"])


def _build_service(
    session: AsyncSession,
    storage: LocalStorageAdapter,
    export_root: str | None,
) -> MediaLibraryService:
    from pathlib import Path

    root = export_root or get_settings().media_export_root or None
    return MediaLibraryService(session, storage, export_root=Path(root) if root else None)


# =====================================================================
# Провайдеры (без ключей → 503)
# =====================================================================


@router.post(
    "/search",
    response_model=list[MediaSearchResultOut],
    summary="Поиск изображений у провайдера",
    dependencies=[Depends(rate_limit_ai)],
)
async def search_images(
    request: MediaSearchRequest,
    provider: ImageSearchProvider | None = Depends(get_image_search_provider),
) -> list[MediaSearchResultOut]:
    """Поиск изображений. Результаты не импортируются автоматически: права неизвестны."""
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Провайдер поиска изображений не настроен",
        )
    try:
        results = await provider.search(
            request.query, limit=request.limit, orientation=request.orientation
        )
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc

    return [
        MediaSearchResultOut(
            provider=item.provider,
            provider_id=item.provider_id,
            source_url=item.source_url,
            thumbnail_url=item.thumbnail_url,
            author=item.author,
            license_name=item.license_name,
            license_url=item.license_url,
            width=item.width,
            height=item.height,
            description=item.description,
        )
        for item in results
    ]


@router.post(
    "/generate",
    response_model=MediaItemOut,
    status_code=status.HTTP_201_CREATED,
    summary="Сгенерировать изображение",
    dependencies=[Depends(rate_limit_ai)],
)
async def generate_image(
    request: MediaGenerateRequest,
    session: AsyncSession = Depends(get_session),
    storage: LocalStorageAdapter = Depends(get_storage_adapter),
    provider: ImageGenerationProvider | None = Depends(get_image_generation_provider),
) -> MediaAsset:
    """Генерирует изображение и сохраняет его в медиатеку.

    Права по умолчанию `unclear`: публикация запрещена, пока владелец не
    подтвердит статус через `PATCH /media/{id}/rights`.
    """
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Провайдер генерации изображений не настроен",
        )

    channel = await session.scalar(select(Channel).where(Channel.id == request.channel_id))
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Канал не найден")

    try:
        generated = await provider.generate(
            request.prompt, width=request.width, height=request.height
        )
        stored = await storage.save_bytes(
            generated.image_bytes,
            filename="generated",
            mime_type=generated.mime_type,
        )
    except MediaValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc

    service = _build_service(session, storage, None)
    asset = await service.register_generated(
        channel_id=channel.id,
        provider=generated.provider,
        prompt=request.prompt,
        stored=stored,
        width=generated.width or request.width,
        height=generated.height or request.height,
    )
    await session.commit()
    await session.refresh(asset)
    return asset


# =====================================================================
# Список и карточка
# =====================================================================


@router.get("", response_model=list[MediaItemOut], summary="Список медиатеки")
async def list_media(
    kind: str | None = Query(default=None, description="Тип медиа"),
    rights_status: str | None = Query(default=None, description="Статус прав"),
    source_type: str | None = Query(default=None, description="Источник"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
    storage: LocalStorageAdapter = Depends(get_storage_adapter),
) -> list[MediaAsset]:
    service = _build_service(session, storage, None)
    return await service.list_items(
        kind=kind,
        rights_status=rights_status,
        source_type=source_type,
        limit=limit,
        offset=offset,
    )


@router.get("/{asset_id}", response_model=MediaItemOut, summary="Карточка медиа")
async def get_media(
    asset_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: LocalStorageAdapter = Depends(get_storage_adapter),
) -> MediaAsset:
    service = _build_service(session, storage, None)
    asset = await service.get(asset_id)
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Медиа не найдено")
    return asset


# =====================================================================
# Ингест из Telegram-экспорта
# =====================================================================


@router.post(
    "/{asset_id}/ingest",
    response_model=MediaItemOut,
    summary="Скопировать медиа из экспорта в хранилище",
)
async def ingest_media(
    asset_id: uuid.UUID,
    export_root: str | None = Query(
        default=None, description="Каталог оригинального Telegram-экспорта"
    ),
    session: AsyncSession = Depends(get_session),
    storage: LocalStorageAdapter = Depends(get_storage_adapter),
) -> MediaAsset:
    service = _build_service(session, storage, export_root)
    try:
        asset = await service.ingest_from_export(asset_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MediaValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc

    await session.commit()
    await session.refresh(asset)
    return asset


# =====================================================================
# Права и проверка использования
# =====================================================================


@router.patch(
    "/{asset_id}/rights",
    response_model=MediaItemOut,
    summary="Подтвердить/изменить права на медиа",
)
async def update_media_rights(
    asset_id: uuid.UUID,
    request: MediaRightsUpdate,
    session: AsyncSession = Depends(get_session),
    storage: LocalStorageAdapter = Depends(get_storage_adapter),
) -> MediaAsset:
    service = _build_service(session, storage, None)
    try:
        asset = await service.set_rights(
            asset_id,
            rights_status=request.rights_status,
            license_name=request.license_name,
            license_url=request.license_url,
            author=request.author,
            description=request.description,
            notes=request.notes,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MediaValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    await session.commit()
    await session.refresh(asset)
    return asset


@router.post(
    "/{asset_id}/usage-check",
    response_model=MediaUsageDecisionOut,
    summary="Можно ли использовать медиа в публикации",
)
async def check_media_usage(
    asset_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    storage: LocalStorageAdapter = Depends(get_storage_adapter),
) -> MediaUsageDecisionOut:
    """Fail-closed: публикация разрешена только при подтверждённых правах и файле."""
    service = _build_service(session, storage, None)
    try:
        decision = await service.usage_decision(asset_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return MediaUsageDecisionOut(
        allowed=decision.allowed,
        reason=decision.reason,
        rights_status=decision.rights_status,
        has_file=decision.has_file,
    )
