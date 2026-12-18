# MANU AI — Интеграция с Hermes

**Версия:** 1.0
**Дата:** 2026-11-24
**Основание:** MASTER PROMPT §3.1, §3.3, ADR-001, ADR-002

---

## 1. Статус

| Пункт | Значение |
| --- | --- |
| Hermes установлен | ❌ **Нет** (§2 п.1) |
| Версия зафиксирована | — (будет при установке) |
| Документация изучена | ✅ да, 2026-11-24 |
| Способ установки выбран | ✅ официальный POSIX installer |
| Механизм интegration выбран | ✅ HTTP API server (ADR-002) |

**Важно:** интерфейс описан на основе **официальной документации**, а не предположений. После установки будет сверен с `GET /v1/capabilities`.

---

## 2. Установка на Ubuntu 24.04

### 2.1 Системные требования (по документации)

| Требование | Значение |
| --- | --- |
| ОС | Linux (Ubuntu/Debian/RHEL-семейство), glibc |
| Python | **3.14** (управляется PM, не системный) |
| Прerequisities | `git`, `curl`, `tar`, утилиты SHA-256 |
| Память | ≥ 4 GB рекомендуется (для MANU-стека — ≥ 8 GB) |
| Диск | ≥ 10 GB для Hermes, ≥ 20 GB для полного стека MANU |
| Сеть | доступ к LLM-провайдерам |

Дополнительно PM может потребовать `libatomic1` (для managed Node.js) — устанавливается пакетным менеджером.

### 2.2 Установка (официальный способ)

```bash
# 1. Создать отдельного пользователя службы (НЕ root)
sudo useradd -m -s /bin/bash hermes
sudo su - hermes

# 2. Установить прerequisities (от root)
sudo apt-get update
sudo apt-get install -y git curl tar coreutils

# 3. Официальный установщик (под пользователем hermes)
curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash

# 4. Перезагрузить shell
source ~/.bashrc

# 5. Проверка
hermes --version
hermes doctor
```

**Размещение:**

| Элемент | Путь |
| --- | --- |
| Исходники | `~/.hermes/hermes-agent/` |
| CLI-обёртка | `~/.local/bin/hermes` |
| Данные пользователя | `~/.hermes/` (`HERMES_HOME`) |
| Логи | `~/.hermes/logs/install.log` |

**Root не используется** (§3.1).

### 2.3 Альтернатива: Docker (рекомендуется для MANU)

Репозиторий содержит `docker-compose.yml` и `Dockerfile`.

```bash
# Официальный образ + docker-compose
HERMES_UID=$(id -u) HERMES_GID=$(id -g) docker compose up -d
```

Официальный образ:
- монтирует `~/.hermes` → `/opt/data`;
- работает под непривилегированным пользователем `hermes` (uid 10000) через `gosu`;
- `HERMES_WRITE_SAFE_ROOT=/opt/data` устанавливается автоматически;
- **не** даёт Docker socket контейнеру;
- dashboard слушает `127.0.0.1` по умолчанию.

> **Выбор для MANU:** Docker (ADR-001) — потому что изоляция достигается на уровне контейнера, а не конфигурации.

### 2.4 Этапы установки (§16)

1. ✅ Изучить официальную документацию — **выполнено**
2. Проверить системные требования — после доступа к VPS
3. Выбрать способ установки — **Docker** (ADR-001)
4. Подготовить отдельное окружение — профиль `manu`, отдельная сеть
5. Установить Hermes
6. Настроить LLM-провайдера — `hermes model`
7. Проверить базовый диалог — `hermes chat -q "тест"`
8. Проверить доступные инструменты — `hermes tools`
9. Настроить безопасные права — `approvals`, egress allowlist
10. **Зафиксировать версию и конфигурацию** — в `docs/DEPLOYMENT.md`
11. Подготовить процедуру обновления и восстановления

---

## 3. Конфигурация профиля `manu`

### 3.1 Изоляция (ADR-001)

```bash
# Профиль создаётся через Hermes
hermes profile create manu
```

```
~/.hermes/profiles/manu/
├── config.yaml      # свои настройки
└── .env             # СВОИ секреты
```

### 3.2 `config.yaml` профиля `manu`

```yaml
approvals:
  mode: smart
  timeout: 300
  cron_mode: deny
  single_query_mode: deny
  unattended_mode: deny        # ★ API-сессии: отказ без живого человека
  deny:                        # ★ глобально, ДО yolo и mode:off
    - "*psql*"
    - "*5432*"
    - "*PUBLISH*"
    - "*TELEGRAM*"
    - "*docker socket*"

terminal:
  backend: docker              # выполнение команд — в изолированном контейнере
  docker_forward_env: []       # явный allowlist; пусто = секреты не попадают

gateway:
  allow_all_users: false       # ★ ни в коем случае не true
```

### 3.3 `.env` профиля `manu` (только свои секреты)

```bash
# LLM-провайдер Hermes
ANTHROPIC_API_KEY=...          # или OPENROUTER_API_KEY / OPENAI_API_KEY

# API server
API_SERVER_ENABLED=true
API_SERVER_HOST=127.0.0.1
API_SERVER_PORT=8642
API_SERVER_KEY=<сгенерировать, 32+ симв>

# НЕ здесь: токены публикации, ключи БД MANU, .env MANU
```

### 3.4 Чего в профиле `manu` НЕТ

| Отсутствует | Причина |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` (публикация) | §3.3 — Hermes не имеет доступа к публикации |
| `DATABASE_URL` MANU | §3.2 — MANU не зависит от компонентов Hermes и наоборот |
| `.env` MANU AI | §14 — не монтируется |
| Docker socket | §14 |
| Секреты MANU Approval Bot | §14 |

---

## 4. Включение API server

### 4.1 Настройка (фактическая схема: Hermes на хосте, MANU — в Docker Compose)

API server — платформенный адаптер шлюза Hermes (общий multiplex-слушатель),
поэтому общесистемные настройки лежат в `~/.hermes/.env`:

```bash
# ~/.hermes/.env — gateway-level (общий multiplex-слушатель)
API_SERVER_ENABLED=true
API_SERVER_HOST=172.17.0.1     # docker0 хоста: доступен ТОЛЬКО из Docker-сетей хоста
API_SERVER_PORT=8642
API_SERVER_KEY=<bearer-токен>

# ~/.hermes/profiles/manu/.env — ключ профиля для маршрута /p/manu/...
API_SERVER_KEY=<тот же bearer-токен>
```

MANU обращается к профилю `manu` через префикс multiplex-маршрута:

```bash
# /opt/anu-ai/.env
HERMES_BASE_URL=http://host.docker.internal:8642/p/manu
HERMES_API_KEY=<тот же bearer-токен>
```

`host.docker.internal` резолвится в `172.17.0.1` через
`extra_hosts: ["host.docker.internal:host-gateway"]` у сервисов `backend` и `worker`
в `docker-compose.yml`.

> - Hermes и MANU на одном хосте без Docker → `HERMES_BASE_URL=http://127.0.0.1:8642/p/manu`,
>   `API_SERVER_HOST=127.0.0.1`.
> - Наружу (в интернет) порт 8642 не публикуется: в `docker-compose.yml` у сервисов
>   MANU нет `ports:` для 8642, а `infra/docker/docker-compose.hermes.yml` публикует
>   порт только на `172.17.0.1:8642:8642` (docker0 хоста).

### 4.2 Запуск / перезапуск

После изменения `API_SERVER_*` нужен перезапуск шлюза Hermes из отдельного shell:

```bash
hermes gateway restart
```

Ожидаемый лог:

```
[Api_Server] API server listening on http://172.17.0.1:8642 (model: hermes-agent)
```

### 4.3 Проверка работоспособности

```bash
# Health (без авторизации)
curl -s http://172.17.0.1:8642/health
# → {"status": "ok", "platform": "hermes-agent", "version": "0.23.5"}

# Возможности — machine-readable (маршрут профиля manu)
curl -s -H "Authorization: Bearer ***" \
     http://172.17.0.1:8642/p/manu/v1/capabilities

# Из контейнера MANU (как ходят backend/worker)
docker exec manu-backend sh -c 'curl -s http://host.docker.internal:8642/health'
```

**`/v1/capabilities` — источник истины** о поддерживаемых функциях текущей версии.

---

## 5. HermesAdapter

### 5.1 Контракт (§3.3)

```python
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

### 5.2 Маппинг

| Метод | HTTP-вызов |
| --- | --- |
| `health_check()` | `GET /health` + `GET /health/detailed` |
| `get_capabilities()` | `GET /v1/capabilities` |
| `run_task(...)` | `POST /v1/runs` (+ `Idempotency-Key`) → `GET /v1/runs/{id}` / `/events` |
| `cancel_task(id)` | `POST /v1/runs/{id}/stop` |

### 5.3 Пример `run_task`

```python
resp = await client.post(
    "http://127.0.0.1:8642/v1/runs",
    headers={
        "Authorization": f"Bearer {api_key}",
        "Idempotency-Key": idempotency_key,   # §6.12 — защита от дублей
    },
    json={
        "input": build_input(task_type, payload),
        "instructions": build_instructions(context),
        "session_id": f"manu-{task_type}",
    },
    timeout=timeout_seconds,
)
run_id = resp.json()["run_id"]
# далее: GET /v1/runs/{run_id} (poll) или GET /v1/runs/{run_id}/events (SSE)
```

### 5.4 Обработка ошибок

| Ситуация | Исключение | Действие |
| --- | --- | --- |
| Нет ответа / connection refused | `HermesUnavailable` | fallback (ADR-006) |
| Превышен `timeout_seconds` | `HermesTimeout` | `cancel_task()` + fallback/отказ |
| HTTP 401/403 (неверный API_SERVER_KEY) | `AdapterAuthError` | статус health `unauthorized`, fallback |
| Невалидный JSON / не тот контракт | `AdapterResponseError` | статус health `protocol_error` |
| Ожидающий approval | `HermesApprovalRequired` | `POST /v1/runs/{id}/approval` из UI |
| Задача failed | `HermesTaskFailed` | audit_logs, статус FAILED |

---

## 6. Fallback (ADR-006)

```
HermesAdapter.run_task()
   ├─ успех → TaskResult(source="hermes")
   └─ HermesUnavailable / HermesTimeout
        ├─ task_type ∈ ALLOWED_WITHOUT_HERMES → DirectLLMRouter
        └─ иначе → отказ (fail-closed) + audit_logs
```

`ALLOWED_WITHOUT_HERMES` (конфигурируемый):
`text_generation`, `classification`, `embedding`, `summarize`.

Задачи, требующие инструментов Hermes (веб-поиск, браузер, MCP), при его отсутствии → **отказ**, не имитация.

---

## 7. Изоляция (ADR-001)

### 7.1 Сетевая сегментация

```
Docker-сеть manu_hermes:
  allowlist:  api.openai.com, api.anthropic.com, openrouter.ai,
              api.google.com, portal.nousresearch.com
  deny:       БД MANU (postgres:5432), host network,
              api.telegram.org (с токеном публикации)
```

### 7.2 Монтирования

| Ресурс | В Hermes-контейнер |
| --- | --- |
| `~/.hermes` | ✅ `/opt/data` (свой профиль) |
| `.env` MANU | ❌ |
| PostgreSQL MANU | ❌ |
| Docker socket | ❌ |
| `data/media` MANU | ❌ (или read-only при необходимости) |

### 7.3 Гарантия публикации

**Техническая, не декларативная:**
- `PublishingService` живёт в MANU backend.
- Токен канала — только в `.env` MANU.
- У Hermes этого токена **нет** → публикация невозможна даже при компрометации Hermes.

---

## 8. Чек-лист приёмки интеграции

- [ ] `hermes --version` — версия зафиксирована
- [ ] `hermes doctor` — без критических ошибок
- [ ] Профиль `manu` создан, свой `.env`
- [ ] `API_SERVER_ENABLED=true`, ключ задан
- [ ] `GET /health` → `{"status":"ok"}`
- [ ] `GET /v1/capabilities` → прочитан и сверён с `HermesAdapter`
- [ ] `POST /v1/runs` → `run_id` получен
- [ ] `GET /v1/runs/{id}` → `status: completed`
- [ ] `POST /v1/runs/{id}/stop` → отмена работает
- [ ] `Idempotency-Key` → повтор возвращает тот же `run_id`
- [ ] **Hermes НЕ имеет доступа к токену публикации** (проверено)
- [ ] **Hermes НЕ имеет доступа к БД MANU** (проверено)
- [ ] `approvals.unattended_mode: deny`
- [ ] `approvals.deny` содержит правила блокировки
- [ ] Egress allowlist настроен
- [ ] Тест: попытка публикации из Hermes → отказ

---

## 9. Обновление и восстановление

```bash
# Обновление (согласно документации)
hermes update

# Проверка после обновления
hermes doctor
curl -s -H "Authorization: Bearer $API_SERVER_KEY" \
     http://127.0.0.1:8642/v1/capabilities   # сверить контракт

# Backup (см. docs/DEPLOYMENT.md)
./infra/scripts/backup-hermes.sh
```

**При изменении контракта API** — обновить `http_adapter.py`, контракт `base.py` не меняется (ADR-002).
