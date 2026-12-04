"""Управление моделями и провайдерами (§10).

Ключи провайдеров пишутся и читаются только OWNER: это секреты.
GET-эндпоинты возвращают конфиги без ключей (`has_api_key`, `api_key_hint`).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_auth, require_owner
from app.core.config import get_settings
from app.db.session import get_session
from app.domain.models import ModelConfig, User
from app.schemas.model_configs import (
    ModelCallOut,
    ModelConfigCreate,
    ModelConfigOut,
    ModelConfigUpdate,
    ModelTestResult,
    PurposesOut,
    ResolutionOut,
    UsageSummaryOut,
)
from app.services.model_calls import list_calls, usage_summary
from app.services.model_configs import (
    PURPOSES,
    ModelConfigError,
    ModelConfigNotFound,
    ModelConfigService,
)

router = APIRouter(prefix="/models", tags=["models"])


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ModelConfigNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ModelConfigError):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _out(config: ModelConfig) -> ModelConfigOut:
    settings = get_settings()
    env_key = bool(settings.anymodel_api_key or settings.llm_api_key)
    out = ModelConfigOut.model_validate(config)
    out.has_api_key = bool(config.api_key_ciphertext) or env_key
    return out


# ------------------------------------------------------------- Назначения


@router.get(
    "/purposes",
    response_model=list[PurposesOut],
    summary="Назначения моделей и что реально используется",
)
async def list_purposes(session: AsyncSession = Depends(get_session)) -> list[PurposesOut]:
    service = ModelConfigService(session)
    result: list[PurposesOut] = []
    for purpose, description in PURPOSES.items():
        resolved = await service.resolve_chain(purpose)
        result.append(
            PurposesOut(
                purpose=purpose,
                description=description,
                source=resolved.source,
                model=resolved.model,
                host=_host(resolved.base_url),
                chain=[config.model for config in resolved.chain],
            )
        )
    return result


@router.get(
    "/resolve/{purpose}",
    response_model=ResolutionOut,
    summary="Цепочка fallback для назначения",
)
async def resolve_purpose(
    purpose: str,
    session: AsyncSession = Depends(get_session),
) -> ResolutionOut:
    service = ModelConfigService(session)
    try:
        resolved = await service.resolve_chain(purpose)
    except ModelConfigError as exc:
        raise _http_error(exc) from exc
    return ResolutionOut(
        purpose=resolved.purpose,
        source=resolved.source,
        chain=[_out(config) for config in resolved.chain],
        models=[config.model for config in resolved.chain]
        or ([resolved.model] if resolved.model else []),
    )


# ---------------------------------------------------- Журнал и затраты


@router.get(
    "/calls",
    response_model=list[ModelCallOut],
    summary="Журнал вызовов моделей (§10)",
)
async def model_calls(
    purpose: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    model: str | None = Query(default=None),
    model_config_id: uuid.UUID | None = Query(default=None),
    since: datetime | None = Query(default=None, description="ISO-время, UTC"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[ModelCallOut]:
    calls = await list_calls(
        session,
        purpose=purpose,
        status=status_filter,
        model=model,
        model_config_id=model_config_id,
        since=since,
        limit=limit,
        offset=offset,
    )
    return [ModelCallOut.model_validate(call) for call in calls]


@router.get(
    "/usage",
    response_model=UsageSummaryOut,
    summary="Токены и затраты за период (§10)",
)
async def model_usage(
    days: int = Query(default=30, ge=1, le=365),
    purpose: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
) -> UsageSummaryOut:
    return UsageSummaryOut(**await usage_summary(session, days=days, purpose=purpose))


# ----------------------------------------------------------------- CRUD


@router.post(
    "",
    response_model=ModelConfigOut,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить провайдера/модель (OWNER)",
)
async def create_config(
    payload: ModelConfigCreate,
    actor: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> ModelConfigOut:
    service = ModelConfigService(session)
    try:
        config = await service.create_config(
            **payload.model_dump(exclude={"api_key"}),
            api_key=payload.api_key,
            created_by_id=actor.id,
        )
    except ModelConfigError as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(config)
    return _out(config)


@router.get(
    "",
    response_model=list[ModelConfigOut],
    summary="Список конфигов (без ключей)",
)
async def list_configs(
    purpose: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    actor: User | None = Depends(require_auth),
    session: AsyncSession = Depends(get_session),
) -> list[ModelConfigOut]:
    service = ModelConfigService(session)
    configs = await service.list_configs(purpose=purpose, enabled=enabled)
    return [_out(config) for config in configs]


@router.get("/{config_id}", response_model=ModelConfigOut, summary="Конфиг модели")
async def get_config(
    config_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
) -> ModelConfigOut:
    service = ModelConfigService(session)
    try:
        config = await service.get_config(config_id)
    except ModelConfigError as exc:
        raise _http_error(exc) from exc
    return _out(config)


@router.patch(
    "/{config_id}",
    response_model=ModelConfigOut,
    summary="Обновить конфиг (OWNER)",
)
async def update_config(
    config_id: uuid.UUID,
    payload: ModelConfigUpdate,
    actor: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> ModelConfigOut:
    service = ModelConfigService(session)
    try:
        config = await service.update_config(
            config_id, **payload.model_dump(exclude_unset=True)
        )
    except ModelConfigError as exc:
        raise _http_error(exc) from exc
    await session.commit()
    await session.refresh(config)
    return _out(config)


@router.delete(
    "/{config_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Удалить конфиг (OWNER)",
)
async def delete_config(
    config_id: uuid.UUID,
    actor: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> None:
    service = ModelConfigService(session)
    try:
        await service.delete_config(config_id)
    except ModelConfigError as exc:
        raise _http_error(exc) from exc
    await session.commit()


@router.post(
    "/{config_id}/test",
    response_model=ModelTestResult,
    summary="Проверить соединение с провайдером (OWNER)",
)
async def test_connection(
    config_id: uuid.UUID,
    actor: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
) -> ModelTestResult:
    service = ModelConfigService(session)
    try:
        config = await service.get_config(config_id)
        result = await service.test_connection(config)
    except ModelConfigError as exc:
        raise _http_error(exc) from exc
    return ModelTestResult(
        provider=config.provider, model=config.model, **result
    )


def _host(base_url: str | None) -> str | None:
    if not base_url:
        return None
    without_scheme = base_url.split("://", 1)[-1]
    return without_scheme.split("/", 1)[0]
