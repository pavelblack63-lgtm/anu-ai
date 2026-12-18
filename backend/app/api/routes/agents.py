"""AI-агенты и оркестратор (§7)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.adapters.errors import AdapterError
from app.agents.orchestrator import Orchestrator
from app.agents.roles import ALLOWED_WITHOUT_HERMES, ROLE_TITLES, ROLES, TASK_ROLE
from app.api.deps import get_orchestrator
from app.api.http_errors import adapter_error_to_http
from app.api.rate_limit import rate_limit_ai
from app.schemas.ai import AgentRoleOut, AgentTaskOut, AgentTaskRequest

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("/roles", response_model=list[AgentRoleOut], summary="Роли MANU AI")
async def list_roles() -> list[AgentRoleOut]:
    """Специализированные роли и их права на работу без Hermes."""
    roles = [
        AgentRoleOut(
            code=role,
            title=ROLE_TITLES[role],
            allowed_without_hermes=any(
                TASK_ROLE.get(task) == role for task in ALLOWED_WITHOUT_HERMES
            ),
        )
        for role in ROLES
    ]
    return roles


@router.post(
    "/run",
    response_model=AgentTaskOut,
    summary="Выполнить AI-задачу",
    dependencies=[Depends(rate_limit_ai)],
)
async def run_agent_task(
    request: AgentTaskRequest,
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> AgentTaskOut:
    """Выполнить задачу через Orchestrator (Hermes → fallback LLM)."""
    if request.task_type not in TASK_ROLE:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Неизвестный task_type {request.task_type!r}. "
                f"Допустимые: {', '.join(sorted(TASK_ROLE))}"
            ),
        )

    try:
        result = await orchestrator.run(
            request.task_type,
            request.payload,
            request.context,
            json_output=request.json_output,
        )
    except AdapterError as exc:
        raise adapter_error_to_http(exc) from exc

    return AgentTaskOut(
        source=result.source,
        task_type=result.task_type,
        role=result.role,
        content=result.content,
        data=result.data,
        usage=result.usage,
    )
