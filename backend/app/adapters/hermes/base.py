"""Контракт HermesAdapter (ADR-002).

Единственная точка взаимодействия MANU с Hermes. Конкретный транспорт
(HTTP API server сегодня, при необходимости — CLI/MCP) меняется отдельно,
контракт остаётся неизменным.

Документированные эндпоинты (см. docs/00-AUDIT.md §5, ADR-002):
  GET  /health
  GET  /v1/capabilities
  POST /v1/runs                (+ Idempotency-Key)
  GET  /v1/runs/{id}
  POST /v1/runs/{id}/stop      — отмена
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class HermesHealth:
    """Результат проверки здоровья Hermes."""

    ok: bool
    status: str
    detail: str | None = None


@dataclass(frozen=True)
class HermesRunResult:
    """Состояние задачи Hermes (`/v1/runs/{id}`)."""

    run_id: str
    status: str
    output: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class HermesAdapter(Protocol):
    """Протокол интеграции с Hermes."""

    async def health_check(self) -> HermesHealth:
        """Проверить доступность Hermes."""
        ...

    async def get_capabilities(self) -> dict[str, Any]:
        """Прочитать machine-readable возможности установленной версии."""
        ...

    async def run_task(
        self,
        task_type: str,
        payload: dict[str, Any],
        context: dict[str, Any],
        timeout_seconds: int,
        *,
        idempotency_key: str | None = None,
    ) -> HermesRunResult:
        """Запустить задачу и вернуть её состояние."""
        ...

    async def get_run(self, task_id: str) -> HermesRunResult:
        """Получить состояние задачи по ID."""
        ...

    async def cancel_task(self, task_id: str) -> bool:
        """Отменить задачу (`POST /v1/runs/{id}/stop`)."""
        ...

    async def aclose(self) -> None:
        """Освободить ресурсы транспорта."""
        ...
