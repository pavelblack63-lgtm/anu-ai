"""Журнал вызовов моделей и расчёт затрат (§10).

Принципы:

  * журнал не должен ломать вызов модели — любая ошибка записи гасится;
  * стоимость считается только по данным конфига (`input_cost_per_1k`,
    `output_cost_per_1k`). Если цен нет — `total_cost` остаётся NULL,
    а не подменяется догадкой (§19.5);
  * токены берутся из ответа провайдера; если провайдер их не вернул,
    поля остаются NULL и это видно в отчёте.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session_factory
from app.domain.models import ModelCall, ModelConfig

logger = logging.getLogger("manu.model_calls")


def compute_cost(
    prompt_tokens: int | None,
    completion_tokens: int | None,
    input_cost_per_1k: Decimal | float | None,
    output_cost_per_1k: Decimal | float | None,
) -> tuple[float | None, float | None, float | None]:
    """(input_cost, output_cost, total_cost) или (None, None, None).

    Считаем только если известны и токены, и хотя бы одна цена.
    """
    if prompt_tokens is None and completion_tokens is None:
        return None, None, None
    if input_cost_per_1k is None and output_cost_per_1k is None:
        return None, None, None

    in_cost = (prompt_tokens or 0) / 1000 * float(input_cost_per_1k or 0)
    out_cost = (completion_tokens or 0) / 1000 * float(output_cost_per_1k or 0)
    return round(in_cost, 6), round(out_cost, 6), round(in_cost + out_cost, 6)


@dataclass
class CallOutcome:
    """Что записывать в журнал после вызова модели."""

    provider: str | None
    model: str | None
    operation: str = "chat"
    purpose: str = "unspecified"
    status: str = "ok"
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: int | None = None
    error: str | None = None


class CallRecorder:
    """Пишет вызов в `model_calls` и считает стоимость."""

    def __init__(self, purpose: str = "unspecified") -> None:
        self.purpose = purpose

    async def record(self, outcome: CallOutcome) -> ModelCall | None:
        """Сохраняет запись. Ошибки записи не пробрасываются наружу."""
        try:
            factory = get_session_factory()
            async with factory() as session:
                config = await self._find_config(session, outcome.model)
                input_cost = output_cost = total_cost = None
                if config is not None:
                    input_cost, output_cost, total_cost = compute_cost(
                        outcome.prompt_tokens,
                        outcome.completion_tokens,
                        config.input_cost_per_1k,
                        config.output_cost_per_1k,
                    )
                total_tokens = None
                if outcome.prompt_tokens is not None or outcome.completion_tokens is not None:
                    total_tokens = (outcome.prompt_tokens or 0) + (outcome.completion_tokens or 0)

                # Назначение: из вызова, иначе из конфига модели, иначе общее
                purpose = outcome.purpose or self.purpose
                if purpose in {"", "unspecified"} and config is not None:
                    purpose = config.purpose

                call = ModelCall(
                    model_config_id=config.id if config is not None else None,
                    purpose=purpose,
                    provider=outcome.provider,
                    model=outcome.model,
                    operation=outcome.operation,
                    status=outcome.status,
                    prompt_tokens=outcome.prompt_tokens,
                    completion_tokens=outcome.completion_tokens,
                    total_tokens=total_tokens,
                    input_cost=input_cost,
                    output_cost=output_cost,
                    total_cost=total_cost,
                    currency="USD",
                    latency_ms=outcome.latency_ms,
                    error=(outcome.error or None) and outcome.error[:512],
                )
                session.add(call)
                await session.commit()
                await session.refresh(call)
                return call
        except Exception:  # журнал не должен ронять вызов модели
            logger.warning("Не удалось записать вызов модели в журнал", exc_info=True)
            return None

    @staticmethod
    async def _find_config(session: AsyncSession, model: str | None) -> ModelConfig | None:
        """Конфиг с ценами для этой модели (для расчёта стоимости)."""
        if not model:
            return None
        return await session.scalar(
            select(ModelConfig)
            .where(ModelConfig.model == model, ModelConfig.enabled.is_(True))
            .order_by(ModelConfig.priority)
            .limit(1)
        )


class CallTimer:
    """Замер задержки вызова модели."""

    def __init__(self) -> None:
        self._started = time.perf_counter()

    @property
    def elapsed_ms(self) -> int:
        return int((time.perf_counter() - self._started) * 1000)


async def list_calls(
    session: AsyncSession,
    *,
    purpose: str | None = None,
    status: str | None = None,
    model: str | None = None,
    model_config_id=None,
    since: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[ModelCall]:
    stmt = select(ModelCall)
    if purpose:
        stmt = stmt.where(ModelCall.purpose == purpose)
    if status:
        stmt = stmt.where(ModelCall.status == status)
    if model:
        stmt = stmt.where(ModelCall.model == model)
    if model_config_id is not None:
        stmt = stmt.where(ModelCall.model_config_id == model_config_id)
    if since is not None:
        stmt = stmt.where(ModelCall.created_at >= since)
    stmt = stmt.order_by(ModelCall.created_at.desc()).limit(limit).offset(offset)
    return list((await session.scalars(stmt)).all())


async def usage_summary(
    session: AsyncSession,
    *,
    days: int = 30,
    purpose: str | None = None,
) -> dict:
    """Сводка токенов и затрат за период (для контроля расходов §10)."""
    since = datetime.now(UTC) - timedelta(days=days)
    conditions = [ModelCall.created_at >= since]
    if purpose:
        conditions.append(ModelCall.purpose == purpose)

    totals = (
        await session.execute(
            select(
                func.count(ModelCall.id),
                func.count(ModelCall.id).filter(ModelCall.status == "error"),
                func.coalesce(func.sum(ModelCall.prompt_tokens), 0),
                func.coalesce(func.sum(ModelCall.completion_tokens), 0),
                func.coalesce(func.sum(ModelCall.total_cost), 0),
                func.avg(ModelCall.latency_ms),
            ).where(*conditions)
        )
    ).one()

    rows = (
        await session.execute(
            select(
                ModelCall.purpose,
                ModelCall.model,
                func.count(ModelCall.id),
                func.coalesce(func.sum(ModelCall.total_tokens), 0),
                func.coalesce(func.sum(ModelCall.total_cost), 0),
            )
            .where(*conditions)
            .group_by(ModelCall.purpose, ModelCall.model)
            .order_by(func.coalesce(func.sum(ModelCall.total_cost), 0).desc())
        )
    ).all()

    return {
        "period_days": days,
        "calls": int(totals[0] or 0),
        "errors": int(totals[1] or 0),
        "prompt_tokens": int(totals[2] or 0),
        "completion_tokens": int(totals[3] or 0),
        "total_cost": float(totals[4] or 0),
        "avg_latency_ms": round(float(totals[5]), 1) if totals[5] is not None else None,
        "currency": "USD",
        "by_model": [
            {
                "purpose": row[0],
                "model": row[1],
                "calls": int(row[2]),
                "total_tokens": int(row[3] or 0),
                "total_cost": float(row[4] or 0),
            }
            for row in rows
        ],
    }
