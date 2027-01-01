# MANU AI — Архитектура

**Версия:** 1.0
**Дата:** 2026-11-24
**Основание:** MASTER PROMPT §3, §6, §7, §8, §11, §12, §22

---

## 1. Ключевой принцип

```
MANU AI       = специализированная система: знания бренда, бизнес-логика, UX, публикации
```


**Три железных правила:**

1. **Никакой публикации без ручного одобрения OWNER.** (§6.10)
3. **Знания MANU изолированы** от других агентов и проектов. (§2 п.12)

---

## 2. Схема сервисов

1. Caddy направляет HTTPS-запросы на фронтенд MANU. Фронтенд отдаёт дашборд и проксирует API в FastAPI.
2. API и воркер хранят данные в PostgreSQL, а очереди работают через Redis.
3. Редакционные задачи передаются в службу Codex через Unix-сокет.
4. Бот согласования отправляет владельцу карточки. Сервис публикации отдельно проверяет действующее согласование.

## 3. Сервис Codex

Текстовые задачи выполняются через локальный Unix-сокет. См. [ADR-007](adr/ADR-007-Codex.md).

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
│   ├── USER_GUIDE.md
│   └── adr/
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

## 6. Изоляция исполнителя

Сокет и процесс Codex изолированы от БД и токенов Telegram.

## 7. Подключение LLM (§10, ADR-006)

### 7.1 Два независимых канала

| Канал | Кому | Зачем |
| --- | --- | --- |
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

Редакционные задачи выполняет Codex. Текущая конфигурация описана в ADR-007 и инструкции для службы Codex.
