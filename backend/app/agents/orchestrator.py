"""MANU Orchestrator (§7.1).

Единая точка выполнения AI-задач:

1. Если Hermes доступен и включён — задача уходит в Hermes (`/v1/runs`).
2. Если Hermes недоступен/ошибся, а тип задачи разрешён без Hermes
   (ADR-006) — fallback на прямой LLM API.
3. Иначе — `AIUnavailable` (честный отказ, без фейковых ответов).

Роль выбирается по типу задачи и получает инструкцию из
`prompts/<role>/system.md`.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.adapters.errors import (
    AdapterError,
    AdapterResponseError,
    AIUnavailable,
)
from app.adapters.hermes.base import HermesAdapter
from app.adapters.llm.base import LLMAdapter
from app.agents.roles import ALLOWED_WITHOUT_HERMES, ROLE_TITLES, TASK_ROLE

# Ограничения контекста, чтобы не отправлять в модель лишние мегабайты
MAX_CONTEXT_CHARS = 20_000
MAX_RETRIES_AFTER_ERROR = 1


@dataclass
class AIResult:
    """Результат выполнения AI-задачи."""

    source: str  # "hermes" | "llm"
    task_type: str
    role: str
    content: str
    data: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class AITaskRunner(Protocol):
    """Минимальный контракт исполнителя AI-задач (Orchestrator или тест-дублёр)."""

    async def run(
        self,
        task_type: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
        *,
        json_output: bool = False,
        timeout_seconds: int | None = None,
    ) -> AIResult: ...


class PromptLoader:
    """Загружает инструкцию роли из prompts/<role>/system.md."""

    def __init__(self, prompts_dir: Path) -> None:
        self.prompts_dir = Path(prompts_dir)

    def load(self, role: str) -> str:
        path = self.prompts_dir / role / "system.md"
        if path.is_file():
            return path.read_text(encoding="utf-8").strip()
        # Неизвестная роль → инструкция оркестратора, иначе минимальная
        fallback = self.prompts_dir / "orchestrator" / "system.md"
        if fallback.is_file():
            return fallback.read_text(encoding="utf-8").strip()
        return (
            f"Ты — роль {role} в MANU AI. Русский язык. Не выдумывай факты, статистику и источники."
        )


def _extract_content(output: dict[str, Any] | None) -> str | None:
    """Достаёт текст из output Hermes (структура может отличаться)."""
    if not output:
        return None
    for key in ("content", "text", "result", "answer", "message"):
        value = output.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3:
            return "\n".join(lines[1:-1]).strip()
    return stripped


def parse_json_content(content: str) -> dict[str, Any] | None:
    """Пытается разобрать JSON-объект из ответа модели."""
    candidate = _strip_code_fence(content)
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        # Иногда модель добавляет пояснение до/после JSON
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            parsed = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError:
            return None
    return parsed if isinstance(parsed, dict) else None


class Orchestrator:
    """Координатор AI-задач."""

    def __init__(
        self,
        *,
        hermes: HermesAdapter | None,
        llm: LLMAdapter | None,
        prompts_dir: Path,
        hermes_timeout: int = 300,
        llm_temperature: float = 0.7,
        llm_max_tokens: int = 2000,
        poll_interval: float = 2.0,
    ) -> None:
        self.hermes = hermes
        self.llm = llm
        self.prompts = PromptLoader(prompts_dir)
        self.hermes_timeout = hermes_timeout
        self.llm_temperature = llm_temperature
        self.llm_max_tokens = llm_max_tokens
        self.poll_interval = poll_interval

    @property
    def is_available(self) -> bool:
        """Есть ли хотя бы один исполнитель (Hermes или LLM)."""
        return self.hermes is not None or self.llm is not None

    async def run(
        self,
        task_type: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
        *,
        json_output: bool = False,
        timeout_seconds: int | None = None,
    ) -> AIResult:
        role = TASK_ROLE.get(task_type, "orchestrator")
        context = context or {}
        timeout = timeout_seconds or self.hermes_timeout

        hermes_error: Exception | None = None
        if self.hermes is not None:
            try:
                return await self._run_via_hermes(
                    role, task_type, payload, context, timeout, json_output
                )
            except AdapterError as exc:
                hermes_error = exc

        if task_type not in ALLOWED_WITHOUT_HERMES:
            raise AIUnavailable(
                f"Задача «{task_type}» требует Hermes, но он недоступен"
                + (f": {hermes_error}" if hermes_error else "")
            )

        if self.llm is None:
            raise AIUnavailable(
                "Нет ни Hermes, ни настроенного LLM-провайдера. Задайте llm_base_url и llm_api_key."
            )

        return await self._run_via_llm(role, task_type, payload, context, json_output)

    # --- Hermes ---------------------------------------------------------

    async def _run_via_hermes(
        self,
        role: str,
        task_type: str,
        payload: dict[str, Any],
        context: dict[str, Any],
        timeout: int,  # noqa: ASYNC109 — timeout уходит в Hermes
        json_output: bool,
    ) -> AIResult:
        assert self.hermes is not None
        run = await self.hermes.run_task(
            task_type,
            payload,
            {**context, "role": role, "system_prompt": self.prompts.load(role)},
            timeout,
        )

        # Дождаться завершения, если Hermes вернул асинхронную задачу
        deadline_attempts = max(int(timeout / max(self.poll_interval, 0.1)), 1)
        attempts = 0
        while run.status not in ("completed", "failed", "cancelled", "interrupted"):
            attempts += 1
            if attempts > deadline_attempts:
                await self.hermes.cancel_task(run.run_id)
                raise AdapterResponseError(
                    f"Задача Hermes {run.run_id} не завершилась за {timeout}s"
                )
            await asyncio.sleep(self.poll_interval)
            run = await self.hermes.get_run(run.run_id)

        if run.status != "completed":
            raise AdapterResponseError(
                f"Задача Hermes {run.run_id} завершилась со статусом {run.status}"
            )

        content = _extract_content(run.output)
        if content is None:
            raise AdapterResponseError(f"Hermes не вернул текст результата для {run.run_id}")

        return AIResult(
            source="hermes",
            task_type=task_type,
            role=role,
            content=content,
            data=parse_json_content(content) if json_output else None,
            usage=run.usage,
            raw=run.raw,
        )

    # --- Прямой LLM ------------------------------------------------------

    async def _run_via_llm(
        self,
        role: str,
        task_type: str,
        payload: dict[str, Any],
        context: dict[str, Any],
        json_output: bool,
    ) -> AIResult:
        assert self.llm is not None

        system_prompt = self.prompts.load(role)
        user_prompt = self._build_user_prompt(task_type, payload, context, json_output)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        last_error: Exception | None = None
        for _ in range(MAX_RETRIES_AFTER_ERROR + 1):
            try:
                result = await self.llm.chat(
                    messages,
                    temperature=self.llm_temperature,
                    max_tokens=self.llm_max_tokens,
                    response_format="json" if json_output else None,
                )
            except AdapterError as exc:
                last_error = exc
                continue

            data = parse_json_content(result.content) if json_output else None
            if json_output and data is None:
                last_error = AdapterResponseError("Модель вернула не-JSON при json_output=true")
                continue

            return AIResult(
                source="llm",
                task_type=task_type,
                role=role,
                content=result.content,
                data=data,
                usage={
                    "prompt_tokens": result.usage.prompt_tokens,
                    "completion_tokens": result.usage.completion_tokens,
                },
                raw=result.raw,
            )

        raise last_error or AdapterResponseError("LLM не вернул результат")

    @staticmethod
    def _build_user_prompt(
        task_type: str,
        payload: dict[str, Any],
        context: dict[str, Any],
        json_output: bool,
    ) -> str:
        context_text = json.dumps(context, ensure_ascii=False)[:MAX_CONTEXT_CHARS]
        payload_text = json.dumps(payload, ensure_ascii=False)[:MAX_CONTEXT_CHARS]
        suffix = (
            "\n\nВерни только валидный JSON-объект без пояснений и без markdown."
            if json_output
            else ""
        )
        return (
            f"Тип задачи: {task_type}\n"
            f"Роль: {ROLE_TITLES.get(TASK_ROLE.get(task_type, ''), task_type)}\n\n"
            f"Контекст (JSON):\n{context_text}\n\n"
            f"Данные задачи (JSON):\n{payload_text}{suffix}"
        )
