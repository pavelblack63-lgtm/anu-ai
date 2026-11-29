# ADR-003: Фоновые задачи (background jobs)

**Статус:** принято
**Дата:** 2026-11-24
**Основание:** MASTER PROMPT §11 (стек), §16 (Docker Compose), §6.9 (календарь), §6.12 (публикация)

---

## Контекст

MANU требует долгоживущих и отложенных задач:

- публикация в запланированное время (`scheduled_at`);
- массовый импорт Telegram-архива (2537 сообщений);
- фоновые AI-задачи (генерация, research, fact-check) с прогрессом в UI;
- регулярная аналитика и backup.

Требования §11: **Celery или обоснованный аналог**, Redis.

**Ограничения среды (из аудита):** 2 vCPU, 3.8 GB RAM — полный стек разворачивается на VPS, не здесь.

---

## Решение

**Celery + Redis + отдельный воркер-контейнер.**

### 1. Компоненты

| Компонент | Роль |
| --- | --- |
| Redis | broker + result backend, кэш, rate-limit счётчики |
| Celery worker | выполнение задач |
| Celery beat | периодические задачи (аналитика, backup, проверка расписания) |
| FastAPI | enqueue задач, отдача статуса через WebSocket/SSE |

### 2. Классы задач

```
backend/app/workers/
├── tasks_import.py       # import_telegram_archive
├── tasks_publish.py      # publish_scheduled  (★ единственная публикация)
├── tasks_ai.py           # generate_post, run_research, fact_check
├── tasks_analytics.py    # collect_metrics, daily_report
└── tasks_maintenance.py  # backup, cleanup, knowledge_indexing
```

### 3. Идемпотентность (§6.12)

Каждая задача публикации обязана иметь `idempotency_key`:

```python
@celery_app.task(bind=True, max_retries=3)
def publish_scheduled(self, job_id: str, idempotency_key: str):
    # Повторная задача НЕ создаёт дублирующий пост:
    # уникальный индекс на publish_jobs.idempotency_key
    # + проверка в PublishingService.publish()
    ...
```

**Правило:** повтор задачи не должен создать второй пост. Гарантируется `UNIQUE(idempotency_key)` + `SELECT ... FOR UPDATE`.

### 4. Расписание публикаций

`celery-beat` периодически (каждую минуту) ищет `publish_jobs` со статусом `SCHEDULED` и `scheduled_at <= now()` и ставит `publish_scheduled`.

**Но:** beat только **ставит** задачу. Решение о публикации принимает `PublishingService` (ADR-004). Обход невозможен.

### 5. Неопределённый результат Telegram (§6.12)

```python
try:
    result = await telegram.send(...)
except TelegramUncertainResult:
    # НЕ повторяем слепо. Переводим на ручную сверку.
    job.status = "MANUAL_RECONCILIATION"
    notify_owner(job)
    return
```

### 6. Наблюдаемость

- Прогресс AI-задач → `agent_tasks.progress` + SSE в Dashboard.
- Все статусы → `audit_logs`.

---

## Альтернативы (отклонены)

| Альтернатива | Почему отклонена |
| --- | --- |
| **APScheduler внутри FastAPI** | привязывает расписание к процессу API; при рестарте теряются задачи; нет изоляции тяжёлых AI-операций от HTTP. Допустим только как упрощение на Этапе 2. |
| **asyncio-задачи в FastAPI** | гибель при рестарте процесса; публикация в 03:00 потеряна. |
| **`cron` на хосте** | нарушает §6.12 — публикация должна идти через MANU Publishing Service с проверкой approval. Внешний cron обходит контур. |
| **Hermes cron** | Hermes не должен управлять публикацией (§3.3). Допустим для непубликационных задач в профиле `manu`, но не для publish. |
| **RQ / Dask / Arq** | §11 прямо указывает Celery; альтеративы потребовали бы ADR-обоснования без выигрыша. |

---

## Последствия

**Положительные:**
- Устойчивость к рестартам (Redis persistence + повтор задач).
- Чёткое разделение: API — принимает, worker — выполняет.
- Идемпотентность публикации гарантируется на двух уровнях.

**Отрицательные:**
- Ещё один контейнер и ещё одна точка отказа.
- Требует настройки beat-расписания.

**Риски:**
- Потеря задачи при падении Redis → **митигация:** Redis AOF + восстановление из `publish_jobs` (источник истины — БД, не очередь).
- Двойная постановка задачи → **митигация:** `idempotency_key` + `UNIQUE`.

---

## Связанные решения

- ADR-004 — почему задача не публикует без approval
- ADR-002 — AI-задачи идут через HermesAdapter
