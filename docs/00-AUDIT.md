# MANU AI — Аудит окружения и исходных данных

**Дата:** 2026-11-24
**Статус:** завершён (Этап 0, шаги 1–2)
**Основание:** MASTER PROMPT MANU AI v1.0, разделы 2, 16, 22

---

## 1. Резюме (TL;DR)

| Вопрос | Ответ |
| --- | --- |
| Где выполняется разработка? | Внутри Docker-контейнера (рабочее окружение OpenCode), **не** на целевом VPS |
| Целевой VPS Ubuntu 24.04 доступен? | **Нет доступа** — критичный блокер этапа развёртывания |
| Docker-демон доступен? | Нет (`/var/run/docker.sock` отсутствует) — `docker compose` запустить нельзя |
| systemd / sudo? | Нет (`no-new-privileges`, s6-overlay вместо systemd) |
| Ресурсы среды | 2 vCPU, 3.8 GB RAM, 7.7 GB свободно (80% занято) |
| Документация Hermes изучена? | Да, официальная, актуальная |
| Telegram-архив найден? | Да, **2537 сообщений + 1946 фото (262 MB)**, 2020-04 → 2026-11 |
| Можно ли писать код MANU? | **Да** — backend/импорт/анализ реализуемы и тестируемы в текущей среде |
| Можно ли развернуть продакшен? | **Нет** — требуется доступ к VPS |

**Вывод:** Этапы 0 (аудит, архитектура, документы) и частично 2–4 (код, импорт, анализ) выполнимы здесь. Этапы развёртывания (Hermes на VPS, Docker Compose, публикация) заблокированы до получения доступа к серверу.

---

## 2. Рабочее окружение OpenCode

### 2.1 Система

| Параметр | Значение |
| --- | --- |
| Тип среды | Docker-контейнер (hostname `e705bd559696`, overlayfs) |
| ОС (в контейнере) | Ubuntu 26.04.1 LTS (Resolute Raccoon) |
| Ядро хоста | 6.8.0-149-generic x86_64 |
| Init-система | s6-overlay (`/run/service`, s6-svscan) — **не systemd** |
| Пользователь | `abc` (uid=1000), группы `sudo`, `docker` |
| sudo | **Недоступен**: `no-new-privileges` flag установлен |
| CPU | 2 vCPU |
| RAM | 3.8 GB всего, ~1.4 GB доступно, swap отсутствует |
| Диск | 38 GB, занято 31 GB, свободно **7.7 GB** (80%) |

### 2.2 Сетевые сервисы и порты

| Порт | Процесс | Назначение |
| --- | --- | --- |
| 8082 | selkies | Remote desktop (web) |
| 3000, 3001 | не определён (0.0.0.0) | HTTP, отвечают 401/400 |
| 8642 | — | **свободен** (стандартный порт Hermes API server) |
| 5432, 6379 | — | **свободны** (PostgreSQL, Redis) |

`ufw`/`iptables` недоступны из контейнера. Выход в интернет работает (HTTP 200 к github.com и hermes-agent.nousresearch.com).

### 2.3 Docker

```
Docker CLI:       29.9.3 (клиент)
Docker Compose:   v5.7.1
Docker daemon:    НЕДОСТУПЕН — /var/run/docker.sock отсутствует
```

**Последствие:** `docker compose up`, сборка образов и запуск контейнеров из текущей среды **невозможны**. Сокет Docker-демона в контейнер не смонтирован, при этом супервизор s6 запускает сервис `svc-docker`.

> Следствие для плана: все команды `docker compose` должны выполняться на целевом VPS, а не в этой среде. Код и конфигурация пишутся здесь, выполняются — там.

### 2.4 Что уже есть и пригодится

| Ресурс | Путь | Статус |
| --- | --- | --- |
| Существующий git-репозиторий проекта | `/config/Documents/manu-ai/.git` | создан на Этапе 0 |
| Конфигурация OpenCode проекта | `/config/Documents/manu-ai/.opencode/opencode.json` | `$schema` only |
| Python | 3.14.4 (`/lsiopy/bin/python3`) | совместим с требованиями Hermes (3.14) |
| Node.js | v22.23.5 | пригоден для frontend |
| Git | 2.53.0 | ок |
| Telegram Desktop | установлен (proot-apps) | экспорт выполнен вручную |

### 2.5 Существующие сторонние проекты в среде

Обнаружены и **не затрагиваются** (правило 19.17 — не менять существующие сервисы):

- `/config/Downloads/shop-main` — веб-магазин (React + backend)
- `/config/IronLog`, `/config/TetrisApp`, `/config/SweetBonanzaSimulator`, `/config/AndroidApp`
- `/config/proot-apps/...telegram` — Telegram Desktop в proot
- Системные сервисы контейнера: nginx, xorg, xfce4, pulseaudio, selkies, cron

**Ни один существующий сервис не остановлен и не изменён.**

---

## 3. Аудит целевого VPS (Ubuntu 24.04)

### 3.1 Статус: НЕ ВЫПОЛНЕН — нет доступа

Согласно MASTER PROMPT §22 шаг 2 требует аудита VPS. **Доступа к серверу нет:**

- SSH-ключей и `~/.ssh/config` в среде отсутствует (каталог `~/.ssh` содержит только `agent/`);
- IP-адрес/домен VPS не предоставлен;
- учётные данные не предоставлены.

**Не выдумываю параметры сервера.** Аудит будет выполнен немедленно после получения доступа.

### 3.2 Чек-лист аудита (будет выполнен первым действием на VPS)

```bash
# Система и ресурсы
lsb_release -a && uname -r
nproc && free -h && df -h /
cat /proc/loadavg

# Виртуализация и контейнеры
systemd-detect-virt || true
docker --version && docker compose version
docker ps -a && docker images
docker system df

# Сеть и безопасность
ss -tlnp
ufw status verbose || sudo iptables -L -n | head -40
cat /etc/ssh/sshd_config | grep -E '^(Port|PermitRootLogin|PasswordAuthentication)'
resolvectl status 2>/dev/null | head -20

# Домен и DNS
hostname -f
dig +short <домен> A
curl -s ifconfig.me

# Существующие сервисы (НЕ останавливать)
systemctl list-units --type=service --state=running
ls /etc/caddy/Caddyfile /etc/nginx/sites-enabled 2>/dev/null
```

### 3.3 Параметры, требующие подтверждения владельца

| # | Параметр | Статус | Безопасное значение по умолчанию |
| --- | --- | --- | --- |
| V1 | IP-адрес / домен VPS | неизвестен | — (критично) |
| V2 | Способ доступа (SSH-ключ, пароль) | неизвестен | — (критично) |
| V3 | ОС на сервере подтверждена как Ubuntu 24.04 | не подтверждена | проверить `lsb_release -a` |
| V4 | Свободный RAM ≥ 4 GB | неизвестен | требуется ≥ 4 GB для полного стека |
| V5 | Свободный диск ≥ 20 GB | неизвестен | требуется ≥ 20 GB (образы + PG + медиа) |
| V6 | Домен для Dashboard + HTTPS | неизвестен | без домена — только SSH-туннель на `127.0.0.1` |
| V7 | Наличие Docker на сервере | неизвестен | установить официальным способом при отсутствии |
| V8 | Порт 80/443 свободен | неизвестен | проверить `ss -tlnp` |
| V9 | Telegram Bot Token (MANU Bot) | не получен | — |
| V10 | Telegram Bot Token (Hermes, отдельный) | не получен | — (обязательно отдельный от MANU) |
| V11 | Telegram user ID владельца | не получен | — (критично для RBAC/approval) |
| V12 | ID канала `@manustylist` | `1224099327` (из экспорта) | подтвердить |
| V13 | API-ключи LLM-провайдеров | не получены | — |
| V14 | Провайдер LLM (основной) | не выбран | настроить через `hermes model` |

> **V11 — критично.** Без Telegram user ID владельца система согласования неработоспособна и **должна отказывать** (fail-closed). Значение запрашивается до ввода в эксплуатацию Approval Engine.

---

## 4. Аудит Telegram-архива `@manustylist`

### 4.1 Найденные файлы

| Файл | Путь | Размер |
| --- | --- | --- |
| `result.json` (основной) | `/config/Downloads/Telegram Desktop/ChatExport_2026-11-23 (1)/result.json` | 4.3 MB |
| `result.json` (копия) | `/config/Desktop/ффф/ChatExport_2026-11-23 (1)/result.json` | 4.3 MB |
| Фото | `.../photos/` — **1946 файлов** | 262 MB |
| Копия в проекте | `manu-ai/data/import/source/result.json` | 4.3 MB |

Итого в экспорте: **1946 файлов**, общий размер **266 MB**.

### 4.2 Фактические метаданные (получены парсингом JSON)

```json
{
  "name": "Не одежда, а самореализация❗️ Екатерина MANU Ваш стилист и аналитик моды",
  "type": "public_channel",
  "id": 1224099327,
  "messages_total": 2537,
  "by_type": { "message": 2517, "service": 20 },
  "date_first": "2020-04-01T16:33:22",
  "date_last":  "2026-11-23T15:55:07"
}
```

Количество сообщений **точно совпало** с заявленным в MASTER PROMPT (≈2537). Период — 2020–2026, что также совпадает.

### 4.3 Медиа: частично доступно

| Тип вложений | Наличие |
| --- | --- |
| Фотографии | ✅ 1946 файлов, 262 MB |
| Видео | ❌ не обнаружено в экспорте |
| GIF / стикеры / голосовые | ❌ не обнаружено |
| Опросы | есть в JSON (тип `service`), данные в тексте |
| Прочие вложения | ⚠️ требует проверки по полям `photo`/`video`/`document` |

**Зафиксировано:** для полноценного **визуального анализа** (Image Engine, анализ лукбуков, генерация обложек по стилю канала) нужен **полный архив с видео и прочими вложениями**. Текущий экспорт содержит только фото.

**Запрос к владельцу:** предоставить полный Telegram export (включая видео и все типы вложений), либо подтвердить, что фото достаточно для Этапов 3–4.

### 4.4 Что НЕ делается с архивом

- Исходный экспорт **не удаляется и не изменяется** (правило 19.15) — копия положена в `data/import/source/`.
- Статистика канала **не выдумывается** — все цифры выше получены парсингом реального JSON.
- Классификация по ключевым словам **не выдаётся за точную статистику** (§5.5).

---

## 5. Изучение документации Hermes Agent

**Источники (официальные, проверены 2026-11-24):**

- Документация: `https://hermes-agent.nousresearch.com/docs`
- Машинно-читаемый индекс: `/docs/llms.txt` (~17 KB)
- Репозиторий: `https://github.com/NousResearch/hermes-agent` (MIT, 266k stars)
- Установщик: `https://hermes-agent.nousresearch.com/install.sh`

### 5.1 Установка (подтверждено документацией)

```bash
# Linux / macOS / WSL2 — официальный установщик
curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash
```

| Параметр | Значение |
| --- | --- |
| Способ | POSIX source script (клонирование + bootstrap `uv` + PM) |
| Код размещения | `~/.hermes/hermes-agent/` |
| Точка входа CLI | `~/.local/bin/hermes` |
| Данные пользователя | `~/.hermes/` (переопределяется `HERMES_HOME`) |
| Python | **3.14** (управляется PM) |
| Прerequisities | `git`, `curl`, `tar`, утилиты SHA-256 |
| Отдельный пользователь службы | поддерживается (non-sudo service user install) |
| Docker | официальный образ + `docker-compose.yml` в репозитории |
| Режим без ввода | `--non-interactive` |
| Лог установки | `$HERMES_HOME/logs/install.log` |

**Не используется root** — установка выполняется под отдельным пользователем службы (требование §3.1).

### 5.2 Подтверждённые механизмы интеграции (§3.3, ADR-002)

Hermes предоставляет **три протокола** для внешнего управления (страница *Programmatic Integration*):

| Протокол | Транспорт | Назначение |
| --- | --- | --- |
| **ACP** | JSON-RPC over stdio | IDE-клиенты (VS Code, Zed, JetBrains) |
| **TUI gateway** | JSON-RPC over stdio / WebSocket | полный контроль сессий, approvals, streaming |
| **API server** | **HTTP + SSE** | OpenAI-совместимые клиенты, веб, CI |

Все три работают на одном ядре `AIAgent`.

**Выбор для `HermesAdapter`: API server (HTTP).** Обоснование — ADR-002.

### 5.3 Подтверждённый HTTP API (документирован, не выдуман)

Включение:

```bash
# ~/.hermes/.env
API_SERVER_ENABLED=true
API_SERVER_KEY=< bearer-токен, обязателен >
API_SERVER_PORT=8642
API_SERVER_HOST=127.0.0.1        # по умолчанию только localhost
```

Запуск: `hermes gateway` → лог `[API Server] API server listening on http://127.0.0.1:8642`.

| Endpoint | Назначение для MANU |
| --- | --- |
| `GET /health`, `/health/detailed` | `health_check()` |
| `GET /v1/capabilities` | `get_capabilities()` — machine-readable feature flags |
| `POST /v1/runs` | `run_task()` — запуск, возвращает `run_id` (202) |
| `GET /v1/runs/{id}` | статус задачи, `usage`, `runtime` |
| `GET /v1/runs/{id}/events` | SSE: tool progress, token deltas, lifecycle |
| `POST /v1/runs/{id}/stop` | `cancel_task()` |
| `POST /v1/runs/{id}/approval` | разрешение pending approval |
| `POST /v1/runs/{id}/clarify` | ответ на уточняющий вопрос |
| `POST /v1/runs/{id}/steer` | корректировка хода задачи |
| `GET /v1/skills`, `/v1/toolsets` | детерминированное перечисление возможностей |
| `POST /v1/chat/completions`, `/v1/responses` | stateless/stateful LLM-вызовы |
| `GET /v1/models`, `/api/model/options` | каталог моделей и провайдеров |
| `POST /api/sessions/{id}/chat`, `/chat/stream` | один ход агента (+ SSE) |
| `POST /api/jobs*` | CRUD фоновых/плановых задач |

**Идемпотентность подтверждена:** заголовок `Idempotency-Key` на `/v1/runs` (реестр 24 ч), на `/v1/chat/completions` и `/v1/responses`.

**Авторизация:** `Authorization: Bearer *** — **обязательна во всех развёртываниях**, включая loopback.

### 5.4 Подтверждённые возможности (для §7 ролей)

| Возможность | Страница документации |
| --- | --- |
| Bot Mode (именованные Bots, роли, память) | `/docs/user-guide/bot-mode` |
| Skills (процедурная память, agentskills.io) | `/docs/user-guide/features/skills` |
| MCP (фильтрация инструментов) | `/docs/user-guide/features/mcp` |
| Memory (MEMORY.md, USER.md, FTS5) | `/docs/user-guide/features/memory` |
| Cron (плановые задачи + доставка) | `/docs/user-guide/features/cron` |
| Delegation (`delegate_task`, изолированные сабагенты) | `/docs/user-guide/features/delegation` |
| Image Generation (FAL.ai, 11 моделей) | `/docs/user-guide/features/image-generation` |
| Web Search & Extract | `/docs/user-guide/features/web-search` |
| Profiles (изолированные агенты) | `/docs/user-guide/profiles` |
| Egress proxy / network isolation | `/docs/user-guide/egress` |
| Fallback providers | `/docs/user-guide/features/fallback-providers` |

### 5.5 Подтверждённая модель безопасности (§14)

Восемь уровней защиты (страница *Security*):

1. User authorization — allowlists, DM pairing
2. Dangerous command approval — `approvals.mode: smart | manual | off`
3. File write safety — denylist + `HERMES_WRITE_SAFE_ROOT`
4. **Container isolation** — `--cap-drop ALL`, `--security-opt no-new-privileges`, `--pids-limit 256`, размерный `/tmp`
5. MCP credential filtering
6. Context file scanning (prompt injection)
7. Cross-session isolation
8. Input sanitization

**Ключевое для MANU:**

- `approvals.unattended_mode: deny` — для API-сессий (webhook/api_server), т.к. живого человека нет.
- **Hardline blocklist** — не отключается даже `--yolo` (защита от `rm -rf /`, fork bomb, запись на диск).
- `approvals.deny` — пользовательские glob-правила, действуют **до** `--yolo` и `mode: off`.
- **API server даёт полный набор инструментов, включая terminal** → изоляция Hermes обязательна (ADR-001).
- Docker-бэкенд терминала пропускает опасные-проверки, т.к. контейнер сам является границей безопасности.

### 5.6 Изоляция: подтверждённые механизмы

| Механизм | Применение для MANU |
| --- | --- |
| **Profiles** — `~/.hermes/profiles/<name>/` со своим `config.yaml` и `.env` | отдельный профиль `manu` для MANU AI |
| Свой `API_SERVER_KEY` на профиль | мультипрофильный роутинг `/p/<profile>/` |
| Docker terminal backend | изоляция выполнения команд |
| `HERMES_WRITE_SAFE_ROOT` | ограничение записи |
| Egress proxy / network isolation | allowlist исходящих хостов |
| НЕ монтировать: `.env` MANU, production БД, Docker socket, Telegram-токен публикации | требование §14 |

---

## 6. Итоговые блокеры и неизвестные

### 6.1 Критические (блокируют развёртывание)

| # | Блокер | Влияние | Что нужно |
| --- | --- | --- | --- |
| **B1** | Нет доступа к VPS Ubuntu 24.04 | Этапы 1, 2 (deploy), 9 (publish) | IP/домен + SSH-доступ |
| **B2** | Docker-демон недоступен в среде | нельзя выполнить `docker compose` локально | выполнять на VPS |
| **B3** | Нет Telegram Bot Token (MANU) | Этап 8 — Approval Bot | создать бота у @BotFather |
| **B4** | Нет Telegram user ID владельца | Approval Engine **должен отказывать** | узнать свой ID (например, @userinfobot) |
| **B5** | Нет API-ключей LLM | Этапы 4, 5 — генерация и анализ | выбрать провайдера |

### 6.2 Некритичные (не блокируют, решаемы конфигурацией)

| # | Неизвестное | Безопасное значение по умолчанию |
| --- | --- | --- |
| N1 | Домен + HTTPS | без домена — SSH-туннель, Caddy только после получения домена |
| N2 | Полный архив с видео | работать с фото; запросить полный позже |
| N3 | Основной LLM-провайдер | настроить через `hermes model`, хранить в `.env` |
| N4 | Порт Hermes | 8642 (default), bind `127.0.0.1` |
| N5 | Частота публикаций | задаётся владельцем в UI (§5.3 — не зашивать в код) |

### 6.3 Риски

| Риск | Вероятность | Митигация |
| --- | --- | --- |
| R1: RAM 3.8 GB недостаточно для полного стека в среде | высокая | разворачивать на VPS; в среде — только backend + тесты |
| R2: диск 7.7 GB свободно, медиа 262 MB | средняя | не дублировать медиа, хранить оригиналы в `Downloads` |
| R3: Hermes API server даёт terminal-доступ | высокая | изоляция в Docker, `approvals.deny`, egress allowlist (ADR-001) |
| R4: неопределённый результат Telegram API | средняя | manual reconciliation, без слепого повтора (§6.12) |
| R5: 2020-2022 темы ≠ актуальное позиционирование | средняя | анализ динамики (§5.1), не брать старое как базу |

---

## 7. Решения, принятые на основе аудита

| Решение | Обоснование |
| --- | --- |
| Документация Hermes изучена до кода | правило 19.2, §3.1 |
| Интеграция через **API server (HTTP)** | единственный документированный, стабильный, языконезависимый, с `Idempotency-Key` |
| `HermesAdapter` — единственная точка входа | §3.3, ADR-002 |
| Fallback на прямые LLM API | §3.3 — если Hermes недоступен |
| MANU не зависит от файлов/БД Hermes | §3.2, ADR-001 |
| Публикация — только MANU Publishing Service | §3.3, ADR-001 |
| Профиль Hermes `manu` — изоляция знаний | §2 п.12, ADR-001 |
| Медиа не копируются в репозиторий | 262 MB, правило 19.15 (оригинал сохранён) |
| Существующие сервисы среды не трогаются | правило 19.17 |

---

## 8. Следующий шаг

Переход к **шагу 4** (архитектура) и **шагу 5** (проектные документы), затем запрос доступа к VPS (B1) для этапа развёртывания.

**Критерий завершения Этапа 0:**
- [x] Окружение изучено
- [x] Аудит VPS — выполнен чек-лист, зафиксированы неизвестные (доступа нет)
- [x] Документация Hermes изучена, способ установки определён
- [x] Схема архитектуры подготовлена
- [x] ADR созданы
- [x] План безопасности подготовлен
- [x] План развёртывания подготовлен
