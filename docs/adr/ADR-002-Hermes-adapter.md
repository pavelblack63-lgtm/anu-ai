# ADR-002: Механизм интеграции HermesAdapter

**Статус:** принято
**Дата:** 2026-11-24
**Основание:** MASTER PROMPT §3.3

---

## Контекст

MANU должен взаимодействовать с Hermes через **единственную точку** — `HermesAdapter`. Требования:

1. Не привязывать MANU к конкретному способу интеграции.
2. Реализовать на основе **реально доступного и документированного** интерфейса.
3. Не выдумывать API (правило 19.3).
4. Предусмотреть fallback на прямые LLM API.

Hermes **не установлен** — значит, интерфейс должен быть подтверждён документацией до написания кода.

---

## Что подтверждено документацией (2026-11-24)

Официальная документация: `https://hermes-agent.nousresearch.com/docs/developer-guide/programmatic-integration`

Hermes предоставляет **три** протокола внешнего управления, все на ядре `AIAgent`:

| Протокол | Транспорт | Определён в |
| --- | --- | --- |
| ACP | JSON-RPC over stdio | `acp_adapter/` |
| TUI gateway | JSON-RPC over stdio / WebSocket | `tui_gateway/server.py` |
| **API server** | **HTTP + SSE** | `gateway/platforms/api_server.py` |

Плюс in-process: `import run_agent.AIAgent` (Python).

### Задокументированный HTTP API (API server)

Включение: `API_SERVER_ENABLED=true`, `API_SERVER_KEY` (**обязателен**), `API_SERVER_PORT=8642`, `API_SERVER_HOST=127.0.0.1`.
Запуск: `hermes gateway`.

| Endpoint | Назначение |
| --- | --- |
| `GET /health`, `/health/detailed` | health |
| `GET /v1/capabilities` | machine-readable feature flags |
| `POST /v1/runs` → `run_id` (202) | запуск задачи |
| `GET /v1/runs/{id}` | статус, `usage`, `runtime` |
| `GET /v1/runs/{id}/events` | SSE: tool progress, lifecycle |
| `POST /v1/runs/{id}/stop` | отмена |
| `POST /v1/runs/{id}/approval` | разрешение approval |
| `POST /v1/runs/{id}/clarify` | ответ на clarify |
| `POST /v1/runs/{id}/steer` | корректировка хода |
| `GET /v1/skills`, `/v1/toolsets` | перечисление возможностей |
| `POST /v1/chat/completions`, `/v1/responses` | LLM-вызовы |
| `GET /v1/models`, `/api/model/options` | каталог моделей |
| `POST /api/sessions/{id}/chat`, `/chat/stream` | ход агента (+ SSE) |
| `POST /api/jobs*` | CRUD фоновых задач |

**Идемпотентность:** `Idempotency-Key` на `/v1/runs` (реестр 24 ч), `/v1/chat/completions`, `/v1/responses`.

---

## Решение

**Основной транспорт — HTTP (API server) через `HermesAdapter` с абстрактным контрактом.**

### 1. Контракт (не знает про транспорт)

```python
# backend/app/adapters/hermes/base.py
from typing import Protocol, Any

class HermesAdapter(Protocol):
    async def health_check(self) -> dict[str, Any]: ...
    async def get_capabilities(self) -> dict[str, Any]: ...
    async def run_task(
        self,
        task_type: str,
        payload: dict[str, Any],
        context: dict[str, Any],
        timeout_seconds: int,
    ) -> dict[str, Any]: ...
    async def cancel_task(self, task_id: str) -> dict[str, Any]: ...
```

### 2. Реализация

```
adapters/hermes/
├── base.py          # Protocol — контракт
├── http_adapter.py  # HTTP + SSE поверх Hermes API server (основная)
├── mapper.py        # task_type → Hermes request; ответ → TaskResult
└── errors.py        # HermesUnavailable, HermesTimeout, HermesApprovalRequired
```

### 3. Маппинг

| Метод | HTTP |
| --- | --- |
| `health_check()` | `GET /health` + `GET /health/detailed` |
| `get_capabilities()` | `GET /v1/capabilities` |
| `run_task(...)` | `POST /v1/runs` (+`Idempotency-Key`) → poll/subscribe |
| `cancel_task(id)` | `POST /v1/runs/{id}/stop` |

`task_type`, `payload`, `context` сериализуются в `input`/`instructions` запроса.

### 4. Fallback

`HermesAdapter` — не единственная реализация. `FallbackRouter` подменяет её на `DirectLLMRouter` при `HermesUnavailable`/`HermesTimeout` (ADR-006).

---

## Альтернативы (отклонены)

| Альтернатива | Почему отклонена |
| --- | --- |
| **TUI gateway JSON-RPC (stdio/WebSocket)** | самый полный функционал, но: stdio-зависимость, single-use tickets, сложность переподключения, отсутствие `Idempotency-Key`. API server уже покрывает потребности MANU (запуск/статус/отмена/события) с более простым контрактом. **Остаётся вариантом**, если понадобится тонкий контроль approvals — реализация меняется в `http_adapter.py`, контракт не меняется. |
| **ACP (stdio JSON-RPC)** | ориентирован на IDE-клиенты (VS Code, Zed, JetBrains). Не подходит для серверной интеграции. |
| **In-process `run_agent.AIAgent`** | связывает жизненный цикл MANU и Hermes в одном процессе, нарушает §3.1 (Hermes — отдельная система) и §3.2 (MANU не должен зависеть от внутренних компонентов). |
| **MCP** | MCP — для подключения внешних серверов инструментов **к** Hermes, а не для управления Hermes извне. Обратное направление. |
| **Прямой доступ к файлам/БД Hermes** | запрещено §3.2 — MANU не зависит от нестабильных компонентов Hermes. |
| **`hermes chat -q` через subprocess** | нет стабильного machine-readable контракта, нет идемпотентности, нет отмены, проблемы с жизненным циклом процесса. |

---

## Последствия

**Положительные:**
- Контракт `base.py` стабилен: смена транспорта не трогает бизнес-логику.
- `Idempotency-Key` даёт повторяемость задач без дублей.
- SSE-события позволяют показывать прогресс в UI (§9.3).
- Документированный, стабильный, языконезависимый интерфейс.

**Отрицательные:**
- Требуется запущенный `hermes gateway` с включённым API server.
- `API_SERVER_KEY` — дополнительный секрет (храним в `.env` Hermes, не в Git).
- API server даёт полный набор инструментов Hermes (включая terminal) → обязательно изоляция (ADR-001).

**Риски:**
- Версия Hermes может изменить контракт → **митигация:** проверка `GET /v1/capabilities` при старте + тесты интеграции + фиксация версии в `docs/DEPLOYMENT.md`.
- `unattended_mode: deny` может блокировать задачи → **митигация:** `POST /v1/runs/{id}/approval` для разрешения из MANU, либо предварительная настройка allowlist.

---

## Связанные решения

- ADR-001 — почему Hermes изолирован
- ADR-003 — как выполняются фоновые задачи
- ADR-006 — поведение при недоступности Hermes
