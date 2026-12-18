# MANU AI — Архитектура

**Версия:** 1.0
**Дата:** 2026-11-24
**Основание:** MASTER PROMPT §3, §6, §7, §8, §11, §12, §22

---

## 1. Ключевой принцип

```
Hermes Agent  = интеллектуальное ядро, исполнитель AI-задач (агентные возможности)
MANU AI       = специализированная система: знания бренда, бизнес-логика, UX, публикации
```

MANU **не** является альтернативой Hermes. MANU **не** зависит от внутренних файлов, БД или нестабильных компонентов Hermes (§3.2).

**Три железных правила:**

1. **Никакой публикации без ручного одобрения OWNER.** (§6.10)
2. **Hermes не имеет доступа к сервису публикации и Telegram-токену публикации.** (§3.3)
3. **Знания MANU изолированы** от других агентов и проектов. (§2 п.12)

---

## 2. Схема сервисов

```
                         ┌──────────────────────────────────────────────┐
                         │              VPS  (Ubuntu 24.04)             │
                         │                                              │
   Владелец ──HTTPS──►   │  ┌──────────┐                                 │
   (Dashboard)           │  │  Caddy   │  TLS, basic auth, rate limit    │
                         │  └────┬─────┘                                 │
                         │       │                                      │
   Владелец ──Telegram─► │  ┌────▼──────────────┐   ┌─────────────────┐  │
   (Approval Bot)        │  │  MANU Backend     │   │  MANU Bot       │  │
                         │  │  FastAPI :8000     │◄──┤  (notify+approve│  │
   Telegram Bot API ◄────┤  │                   │   │   only)         │  │
                         │  │  ┌─────────────┐  │   └─────────────────┘  │
                         │  │  │ Approval    │  │                        │
                         │  │  │ Engine ★    │  │   ┌─────────────────┐  │
                         │  │  └─────────────┘  │   │  MANU Worker    │  │
                         │  │  ┌─────────────┐  │◄──┤  (Celery)       │  │
                         │  │  │ Publishing  │──┼───┼─► Telegram API   │  │
                         │  │  │ Service ★   │  │   │   (канал)        │  │
                         │  │  └─────────────┘  │   └─────────────────┘  │
                         │  └────┬──────────────┘                        │
                         │       │  только HTTP, 127.0.0.1:8642          │
                         │       │  Bearer API_SERVER_KEY                │
                         │       │  Idempotency-Key                       │
                         │  ┌────▼──────────────┐                        │
                         │  │  HermesAdapter    │  ◄── ЕДИНСТВЕННАЯ       │
                         │  │  (единая точка)   │      ТОЧКА ВХОДА       │
                         │  └────┬──────────────┘                        │
                         │       │                                      │
                         │  ┌────▼──────────────────────────────────┐   │
                         │  │  Hermes Agent  (профиль "manu")       │   │
                         │  │  gateway + API server :8642           │   │
                         │  │  • СВОЙ .env, СВОИ секреты            │   │
                         │  │  • БЕЗ доступа к БД MANU              │   │
                         │  │  • БЕЗ Docker socket                  │   │
                         │  │  • БЕЗ токена публикации              │   │
                         │  │  • egress allowlist                   │   │
                         │  └──────────────────────────────────────┘   │
                         │                                              │
                         │  ┌──────────────────────────────────────┐   │
                         │  │  PostgreSQL 16 + pgvector  :5432      │   │
                         │  │  Redis 7                      :6379   │   │
                         │  └──────────────────────────────────────┘   │
                         └──────────────────────────────────────────────┘
                                          │
                                          ▼
                              Fallback (если Hermes недоступен):
                              прямые LLM API через адаптеры §10
```

**★ = модули, недоступные Hermes ни при каких условиях.**

---

## 3. Схема интеграции Hermes ↔ MANU

### 3.1 Протокол

**HTTP + SSE** (Hermes API server), bind `172.17.0.1:8642` (docker0 хоста; вне Docker-схемы — `127.0.0.1:8642`),
маршрут профиля `manu` — `/p/manu/v1/...`, авторизация `Bearer API_SERVER_KEY`.

Выбор обоснован ADR-002. Не предполагается никакой другой интерфейс — только задокументированный.

### 3.2 Внутренний интерфейс MANU (§3.3)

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

### 3.3 Маппинг на реальный API

| Метод адаптера | HTTP-вызов Hermes |
| --- | --- |
| `health_check()` | `GET /health` + `GET /health/detailed` |
| `get_capabilities()` | `GET /v1/capabilities` |
| `run_task(...)` | `POST /v1/runs` (с `Idempotency-Key`) → `GET /v1/runs/{id}` → `GET /v1/runs/{id}/events` |
| `cancel_task(id)` | `POST /v1/runs/{id}/stop` |

`task_type` → сериализуется в `input`/`instructions` запроса. `payload` + `context` → структурированный JSON в `input`.

### 3.4 Транспортный слой

```
adapters/hermes/
├── base.py          # Protocol HermesAdapter
├── http_adapter.py  # реализация поверх HTTP/SSE (основная)
├── mapper.py        # task_type -> Hermes request, ответ -> MANU TaskResult
└── errors.py        # HermesUnavailable, HermesTimeout, HermesApprovalRequired
```

**Интеграция не привязана к способу:** `base.py` — контракт. При смене транспорта меняется только `http_adapter.py` (§3.3 «Не привязывай MANU к конкретному способу интеграции»).

### 3.5 Fallback (§3.3, ADR-006)

```
run_task()
   │
   ├─► HermesAdapter.run_task()  ── успех ──► TaskResult(source="hermes")
   │
   └─► при HermesUnavailable / HermesTimeout
            │
            └─► FallbackRouter.run_task()
                     │
                     ├─► задача в списке ALLOWED_WITHOUT_HERMES?
                     │        нет  → отказ (fail-closed), залогировано
                     │        да   → прямой вызов LLM-адаптера
                     └─► TaskResult(source="direct_llm")
```

**Список разрешённых без Hermes задач — конфигурируемый** (не зашит в код):
`text_generation`, `classification`, `embedding`, `summarize`.

**Задачи, требующие Hermes (инструменты/браузер/поиск):** при отсутствии Hermes — **отказ**, не имитация.

---

## 4. Структура репозитория (§15)

```text
manu-ai/
├── AGENTS.md                     # контекст проекта для AI-ассистентов
├── README.md
├── .env.example                  # шаблон секретов (без реальных значений)
├── docker-compose.yml
│
├── docs/
│   ├── 00-AUDIT.md               # аудит окружения и исходных данных
│   ├── ARCHITECTURE.md           # этот файл
│   ├── DATABASE.md
│   ├── API.md
│   ├── SECURITY.md
│   ├── DEPLOYMENT.md
│   ├── HERMES_INTEGRATION.md
│   ├── USER_GUIDE.md
│   └── adr/
│       ├── ADR-001-Hermes-MANU-boundary.md
│       ├── ADR-002-Hermes-adapter.md
│       ├── ADR-003-Background-jobs.md
│       ├── ADR-004-Approval-engine.md
│       ├── ADR-005-Database-and-RAG.md
│       └── ADR-006-LLM-fallback.md
│
├── backend/
│   ├── app/
│   │   ├── api/                  # роутеры FastAPI
│   │   ├── core/                 # config, security, logging
│   │   ├── domain/               # сущности, value objects, доменные правила
│   │   ├── services/             # бизнес-сервисы
│   │   ├── adapters/
│   │   │   ├── hermes/           # ★ единственная точка входа в Hermes
│   │   │   ├── llm/              # OpenAI, Anthropic, Gemini, OpenRouter, custom
│   │   │   ├── telegram/         # Bot API + публикация
│   │   │   ├── search/           # Research Engine
│   │   │   └── storage/          # S3/локальное хранилище медиа
│   │   ├── agents/               # роли (Orchestrator, Analyst, ...)
│   │   ├── workers/              # Celery-задачи
│   │   ├── db/                   # SQLAlchemy-модели, session
│   │   └── schemas/              # Pydantic-схемы API
│   └── tests/
│
├── frontend/src/
│   ├── app/  components/  features/  pages/
│   ├── hooks/  services/  stores/
│
├── telegram_bot/                 # Approval Bot (уведомления + согласование)
├── prompts/                      # инструкции ролей (orchestrator, writer, ...)
├── skills/                       # MANU-специфичные навыки (НЕ Hermes-память)
├── data/
│   ├── import/source/result.json # Telegram-архив (исходные данные)
│   ├── media/  exports/  backups/
│
└── infra/
    ├── docker/  caddy/  scripts/
```

---

## 5. Модель данных (§12)

**Общие правила:** UUID PK, даты в UTC, миграции через Alembic, неизменяемые версии постов, `content_hash` на каждую версию, уникальность `idempotency_key`, транзакционные смены статуса approval.

### 5.1 Сущности

| Группа | Таблицы |
| --- | --- |
| Доступ | `users`, `roles`, `user_roles` |
| Канал | `channels`, `import_batches`, `imported_messages`, `media_assets` |
| Знания | `knowledge_documents`, `knowledge_chunks` (+ pgvector) |
| Редактура | `rubrics`, `audience_segments`, `content_ideas` |
| Исследования | `research_sources`, `research_claims` |
| Контент | `posts`, `post_versions`, `content_metrics` |
| Согласование | `approvals`, `publish_jobs` |
| AI | `agent_tasks`, `model_configs` |
| Система | `audit_logs`, `app_settings` |

### 5.2 Ключевые связи

```
channels 1─* import_batches 1─* imported_messages *─1 media_assets
posts 1─* post_versions 1─0..1 approvals
posts 1─* publish_jobs
posts *─* research_sources        (через research_claims / связи)
rubrics, audience_segments 1─* posts
knowledge_chunks *─1 knowledge_documents
```

### 5.3 Детали — см. `docs/DATABASE.md`

---

## 6. Механизм изоляции (§3.2, §14, ADR-001)

### 6.1 Уровень 1 — Профиль Hermes

```
~/.hermes/profiles/manu/
├── config.yaml      # свой
├── .env             # СВОИ секреты (НЕ .env MANU)
└── ...              # своя сессия, свои skills, своя память
```

- Знания MANU хранятся **только в PostgreSQL MANU**, не в памяти Hermes.
- Hermes получает контекст **только** через промпт задачи в `run_task()`.
- Запись результатов — **только** в MANU (через ответ задачи).

### 6.2 Уровень 2 — Чего Hermes НЕ видит

| Ресурс | Доступ Hermes |
| --- | --- |
| `.env` MANU AI | ❌ не монтируется |
| PostgreSQL MANU (production) | ❌ не монтируется, нет сети |
| Docker socket | ❌ не монтируется |
| Telegram Bot Token **публикации** | ❌ отсутствует у Hermes |
| Токен MANU Approval Bot | ❌ отсутствует у Hermes |
| Каталог `data/media` MANU | ❌ (по необходимости — read-only, отдельный) |

### 6.3 Уровень 3 — Сеть

```
Hermes-контейнер:
  egress allowlist:  api.openai.com, api.anthropic.com, ... (LLM)
                     api.telegram.org            (только для СВОЕГО бота, если включён)
  DENY:              host.docker.internal:5432   (БД MANU)
                     anything else
```

Реализация: Docker network segmentation + egress proxy (ADR-001).

### 6.4 Уровень 4 — Права в Hermes

```yaml
approvals:
  mode: smart
  unattended_mode: deny          # API-сессии: deny без живого человека
  deny:                          # пользовательские правила ДО yolo/mode:off
    - "*psql*"
    - "*5432*"
    - "*TELEGRAM*"
    - "*PUBLISH*"
terminal:
  backend: docker                # выполнение команд — в контейнере
```

### 6.5 Уровень 5 — Публикация недостижима из Hermes

**Технически гарантировано, а не декларативно:**

- `Publishing Service` живёт в **MANU backend** и читает токен канала из `MANU` `.env`.
- У Hermes **нет** этого токена → даже компрометация Hermes не даёт права публикации.
- `publish_jobs` доступны **только** через MANU API с RBAC.
- Hermes не имеет сетевого доступа к `api.telegram.org` с токеном публикации.

---

## 7. Подключение LLM (§10, ADR-006)

### 7.1 Два независимых канала

| Канал | Кому | Зачем |
| --- | --- | --- |
| **Hermes provider** | профиль `manu` в Hermes | задачи, идущие через агентный цикл (инструменты, поиск, браузер) |
| **MANU LLM adapters** | MANU backend напрямую | fallback, embeddings, классификация, дешёвые операции |

Оба канала **независимы**: отказ одного не ломает другой.

### 7.2 Адаптеры MANU

```
adapters/llm/
├── base.py          # LLMAdapter Protocol
├── openai.py        # OpenAI, OpenRouter (OpenAI-compatible)
├── anthropic.py
├── gemini.py
├── custom.py        # пользовательские OpenAI-compatible endpoints
└── router.py        # выбор по типу задачи + fallback
```

### 7.3 Назначения моделей (§10)

| Роль | Назначение |
| --- | --- |
| primary | основная |
| generation | генерация текста |
| research | исследование |
| classification | классификация |
| embeddings | embeddings |
| vision | vision |
| fact_check | проверка фактов |

Хранятся в `model_configs`, настраиваются через UI. **Один контекст не отправляется в несколько дорогих моделей без необходимости** (§10).

### 7.4 Fallback-цепочка (ADR-006)

```
primary → secondary → tertiary
   │         │          │
   └─ отказ / timeout / rate-limit → следующий
                                     │
                                     └─ все отказали → TaskResult(status=FAILED)
                                                        + audit_logs запись
```

- Лимиты, timeout, приоритет, стоимость — в `model_configs`.
- Журнал вызовов — `agent_tasks` + `audit_logs`.
- **Никакой имитации:** при полном отказе — статус `FAILED`, не пустой текст.

---

## 8. Процесс согласования (§6.10, ADR-004)

### 8.1 Статусы

```
IDEA ─► DRAFT ─► IN_REVIEW ─► APPROVED ─► SCHEDULED ─► PUBLISHING ─► PUBLISHED
                 │            │
                 │            └─► (изменение версии) ─► аннулирование
                 ▼
              REJECTED / CANCELLED / FAILED
```

### 8.2 Диаграмма последовательности

```
Owner            Dashboard        MANU Backend       Publishing        Telegram
  │                  │                 │                  │                │
  │  редактирует     │                 │                  │                │
  ├─────────────────►│                 │                  │                │
  │  "На согласование"│                │                  │                │
  ├─────────────────►├────────────────►│                  │                │
  │                  │                 │ status=IN_REVIEW │                │
  │                  │                 │ version pinned   │                │
  │                  │                 │                  │                │
  │                  │   уведомление   │                  │                │
  │◄─────────────────┼─────────────────┤                  │                │
  │  (Approval Bot: предпросмотр)      │                  │                │
  │                  │                 │                  │                │
  │  "Одобрить"      │                 │                  │                │
  ├─────────────────►├────────────────►│                  │                │
  │                  │  проверка ID=OWNER                  │                │
  │                  │                 │ status=APPROVED  │                │
  │                  │                 │ approved_hash = H(version)        │
  │                  │                 │ approved_by, at   │                │
  │                  │                 │ approved_channel  │                │
  │                  │                 │ scheduled_at      │                │
  │                  │                 │                  │                │
  ... наступает scheduled_at ...
  │                  │                 │                  │                │
  │                  │                 │  1. status?       │                │
  │                  │                 │  2. approval?     │                │
  │                  │                 │  3. H(version)==approved_hash?     │
  │                  │                 │  4. channel?      │                │
  │                  │                 │  5. time?         │                │
  │                  │                 │  6. cancelled?    │                │
  │                  │                 │  7. idempotency   │                │
  │                  │                 ├─────────────────►│                │
  │                  │                 │                  ├─── send ──────►│
  │                  │                 │                  │◄── msg_id ─────┤
  │                  │                 │◄── result ───────┤                │
  │                  │                 │ status=PUBLISHED │                │
  │                  │◄────────────────┤                  │                │
```

### 8.3 Правила (обязательны)

1. Согласование **только от OWNER** (проверка Telegram user ID **и** роли в БД).
2. Сохраняются: `user_id`, `created_at`, `content_hash`, `channel`, `scheduled_at`.
3. **Любое изменение** текста / медиа / форматирования / даты / канала → `approval` аннулируется.
4. Проверка `approval` выполняется **непосредственно перед отправкой** в Telegram.
5. **Ни один** AI-агент, Hermes, cron, worker, API endpoint **не обходит** это правило.

### 8.4 Где живёт проверка

Единственное место — `PublishingService.publish()`:

```python
# ЕДИНСТВЕННАЯ точка публикации во всём проекте
class PublishingService:
    async def publish(self, job_id: UUID, *, idempotency_key: str) -> PublishResult:
        job = await self._load_job_for_update(job_id)     # SELECT ... FOR UPDATE
        self._assert_publishable(job)                     # статус + отмена
        self._assert_approved(job)                        # approval существует
        self._assert_hash_matches(job)                    # H(version) == approved_hash
        self._assert_channel(job)                         # канал совпадает
        self._assert_time(job)                            # время наступило
        await self._reserve_idempotency(idempotency_key)  # UNIQUE constraint
        ...
```

**Инвариант:** не существует второго кодового пути, отправляющего сообщение в канал.

---

## 9. Специализированные роли (§7)

Реализация — **на уровне MANU Orchestrator** (§7: «не обязательно отдельный Hermes-процесс»).

| Роль | Модуль | Инструменты | Ограничения |
| --- | --- | --- | --- |
| MANU Orchestrator | `agents/orchestrator.py` | маршрутизация, сборка контекста | не генерирует контент напрямую |
| Channel Analyst | `agents/channel_analyst.py` | чтение `imported_messages` | read-only |
| Brand Voice Analyst | `agents/brand_voice.py` | чтение сообщений, запись профиля | профиль меняется только с подтверждением |
| Content Strategist | `agents/strategist.py` | `rubrics`, `audience_segments`, календарь | не зашивает доли в код |
| Fashion Research Analyst | `agents/fashion_research.py` | Research Engine | **не выдумывает данные** |
| B2B Fashion Analyst | `agents/b2b_analyst.py` | research + claims | **не выдумывает фин. показатели** |
| B2C Style Assistant | `agents/b2c_assistant.py` | knowledge base | — |
| Post Writer | `agents/post_writer.py` | Brand Voice Profile, knowledge | не копирует старые посты |
| Fact Checker | `agents/fact_checker.py` | research_sources, claims | блокирует критические ошибки |
| Visual Director | `agents/visual_director.py` | Image Engine | не публикует |
| Quality Editor | `agents/quality_editor.py` | оценка качества | не публикует |

Каждая роль = отдельный промпт (`prompts/<role>/`) + белый список инструментов + ограничения доступа.

**Контекст для роли собирает Orchestrator из PostgreSQL MANU, а не из памяти Hermes.**

---

## 10. Редакционный конвейер (сводка §6)

```
Идея ──► Research ──► Генерация ──► Fact-check ──► Редактор ──► Согласование ──► Публикация ──► Аналитика
  │          │            │             │            │              │               │             │
 ideas    research_     posts/       research_    post_versions   approvals    publish_jobs   content_
          sources       versions     claims                      (hash)       (idempotency)  metrics
          research_                              │
          claims                                 ▼
                                          image_assets (Image Engine)
```

Каждый этап — отдельный модуль с собственными тестами.

---

## 11. Нефункциональные требования

| Требование | Решение |
| --- | --- |
| Логирование | структурированное (JSON), без секретов |
| Мониторинг | health checks, `/health/detailed`, метрики |
| Backup | `infra/scripts/backup.sh` → `data/backups/` |
| Версии образов | **закреплены, не `latest`** (§16) |
| HTTPS | Caddy (после получения домена) |
| Rate limiting | Caddy + backend middleware |
| Аудит | `audit_logs` на все изменения |

---

## 12. Критерии готовности

См. MASTER PROMPT §21. Каждый пункт привязан к этапу — см. `docs/DEPLOYMENT.md`.
