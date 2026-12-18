"""Интеграция с Hermes: состояние и возможности (ADR-002)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.adapters.errors import AdapterError
from app.adapters.hermes.base import HermesAdapter
from app.api.deps import get_hermes_adapter
from app.api.http_errors import adapter_error_to_http
from app.core.config import get_settings
from app.schemas.ai import HermesCapabilitiesOut, HermesHealthOut

router = APIRouter(prefix="/hermes", tags=["hermes"])


@router.get("/health", response_model=HermesHealthOut, summary="Состояние Hermes")
async def hermes_health(
    adapter: HermesAdapter = Depends(get_hermes_adapter),
) -> HermesHealthOut:
    settings = get_settings()
    if not settings.hermes_enabled:
        return HermesHealthOut(
            ok=False, status="not_configured", detail="HERMES_ENABLED=false"
        )
    health = await adapter.health_check()
    return HermesHealthOut(ok=health.ok, status=health.status, detail=health.detail)


@router.get(
    "/capabilities",
    response_model=HermesCapabilitiesOut,
    summary="Возможности установленной версии Hermes",
)
async def hermes_capabilities(
    adapter: HermesAdapter = Depends(get_hermes_adapter),
) -> HermesCapabilitiesOut:
    try:
        capabilities = await adapter.get_capabilities()
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc
    if not capabilities:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Hermes вернул пустой список возможностей",
        )
    return HermesCapabilitiesOut(capabilities=capabilities)
