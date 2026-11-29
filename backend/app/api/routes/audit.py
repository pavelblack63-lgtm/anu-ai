"""Журнал действий (только OWNER)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_owner
from app.db.session import get_session
from app.domain.models import User
from app.schemas.auth import AuditLogOut
from app.services.auth import list_audit_logs

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=list[AuditLogOut], summary="Журнал действий")
async def get_audit_logs(
    _: User = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list:
    return await list_audit_logs(session, limit=limit, offset=offset)
