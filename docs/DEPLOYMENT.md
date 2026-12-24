# MANU AI — Развёртывание

**Версия:** 1.0
**Дата:** 2026-11-24
**Основание:** MASTER PROMPT §16, §22 (шаг 6)

---

## 0. Текущий статус

| Этап | Статус | Блокер |
| --- | --- | --- |
| Аудит окружения | ✅ выполнен | — |
| Аудит VPS | ⏸ **не выполнен** | **B1: нет доступа к VPS** |
| Изучение Hermes | ✅ выполнено | — |
| Установка Hermes | ⏸ не начата | B1 |
| MANU Foundation | ⏸ не начата | B1 |
| Публикация | ⏸ не начата | B1, B3, B4 |

**Критический блокер B1:** доступа к VPS Ubuntu 24.04 нет (см. `docs/00-AUDIT.md` §3). До его получения **никакие операции на сервере не выполняются** (правило 19.16).

---

## 1. Предварительные требования

### 1.1 Что нужно получить от владельца

| # | Параметр | Критичность |
| --- | --- | --- |
| B1 | IP / домен VPS + SSH-доступ | 🔴 блокирует всё развёртывание |
| B3 | Telegram Bot Token (MANU Approval Bot) | 🔴 блокирует Этап 8 |
| B4 | Telegram user ID владельца | 🔴 блокирует Approval Engine (fail-closed) |
| B5 | API-ключи LLM-провайдеров | 🟡 блокирует Этапы 4–5 |
| V6 | Домен для HTTPS | 🟢 можно без него (SSH-туннель) |
| V12 | Подтверждение ID канала `1224099327` | 🟢 |

### 1.2 Ресурсы сервера (минимум)

| Ресурс | Минимум | Рекомендация |
| --- | --- | --- |
| RAM | 4 GB | **8 GB** (PG + Redis + backend + worker + Hermes) |
| Disk | 20 GB | 40 GB (медиа 262 MB + образы + бэкапы) |
| CPU | 2 | 4 |
| ОС | Ubuntu 24.04 LTS | — |

---

## 2. Аудит VPS (шаг 2) — выполнить ПЕРВЫМ действием

```bash
# === Система ===
lsb_release -a && uname -r
nproc && free -h && df -h /
cat /proc/loadavg

# === Виртуализация ===
systemd-detect-virt || echo "bare metal / unknown"

# === Docker ===
docker --version && docker compose version || echo "DOCKER NOT INSTALLED"
docker ps -a && docker images
docker system df

# === Порты и сервисы ===
ss -tlnp
systemctl list-units --type=service --state=running

# === Firewall ===
ufw status verbose || sudo iptables -L -n | head -40

# === SSH ===
grep -E '^(Port|PermitRootLogin|PasswordAuthentication)' /etc/ssh/sshd_config

# === Домен и DNS ===
hostname -f
dig +short <домен> A
curl -s ifconfig.me

# === Существующие сервисы — НЕ ОСТАНАВЛИВАТЬ ===
ls /etc/caddy/Caddyfile /etc/nginx/sites-enabled 2>/dev/null
docker ps --format '{{.Names}}\t{{.Ports}}'
```

**Правило:** не останавливать существующие контейнеры и не менять настройки сервера без необходимости (§16).

---

## 3. Структура развёртывания

```
VPS (Ubuntu 24.04)
│
├── Caddy (:80/:443)  ── TLS, rate limit, basic auth
│       │
│       ├── manu.example.com ──► backend:8000
│       └── (опц.) hermes     ──► только через SSH-туннель
│
├── Docker Compose-стек MANU
│   ├── postgres:16 + pgvector   (:5432, внутр. сеть)
│   ├── redis:7                  (:6379, внутр. сеть)
│   ├── backend   (FastAPI)      (:8000, внутр.)
│   ├── worker    (Celery)
│   ├── beat      (Celery beat)
│   ├── frontend  (Vite/nginx)   (:3000, внутр.)
│   └── telegram_bot (Approval Bot)
│
├── Docker Compose Hermes (ОТДЕЛЬНЫЙ файл, ОТДЕЛЬНАЯ сеть)
│   └── hermes (профиль "manu", :8642 на 127.0.0.1)
│
└── volume: ~/.hermes, pgdata, redis-data, manu-media, backups
```

**Два Compose-файла, две сети** — чтобы изоляция Hermes была архитектурной (ADR-001).

---

## 4. Последовательность развёртывания

### Этап 0 — Аудит и проектирование ✅
- [x] Аудит окружения
- [x] Аудит VPS — чек-лист (⏸ ждёт доступа)
- [x] Изучение Hermes
- [x] Архитектура
- [x] ADR-001…006
- [x] План безопасности
- [x] План развёртывания

### Этап 1 — Hermes
1. Доступ к VPS → выполнить аудит (§2)
2. Создать пользователя `hermes` (не root)
3. Установить Docker + Compose (если нет)
4. Развернуть Hermes в Docker (отдельный Compose, отдельная сеть)
5. Создать профиль `manu`, свой `.env`
6. Настроить LLM-провайдера — `hermes model`
7. Включить API server, задать `API_SERVER_KEY`
8. Проверить: `health`, `capabilities`, `POST /v1/runs`
9. Настроить изоляцию: `approvals`, egress allowlist, монтирования
10. **Зафиксировать версию** в §7 настоящего файла
11. Настроить backup `~/.hermes`

**Критерий:** `POST /v1/runs` возвращает `run_id`, задача завершается, `Idempotency-Key` работает. Hermes **не** имеет доступа к токену публикации и БД MANU.

### Этап 2 — MANU Foundation
1. `docker compose up` для postgres, redis, backend, frontend
2. Alembic-миграции
3. Авторизация + RBAC (`users`, `roles`)
4. Seed: OWNER-пользователь + роль
5. Dashboard (метрики, статусы сервисов)
6. Health checks, restart policies

**Критерий:** Dashboard открывается, логин работает, OWNER создан.

### Этап 3 — Импорт Telegram ⭐ ПЕРВЫЙ ВЕРТИКАЛЬНЫЙ СРЕЗ
1. `POST /api/v1/import` с `data/import/source/result.json`
2. Парсинг, дедупликация по `message_id`
3. Сохранение в `imported_messages`, `import_batches`
4. Медиа → `media_assets` (ссылки на файлы)
5. Отчёт импорта (кол-во, ошибки, дубли)
6. Просмотр истории в Dashboard

**Критерий:** 2537 сообщений импортированы, история отображается, отчёт корректен.
**Ограничение этапа:** публикация в реальный канал НЕ подключается (§22).

### Этап 4 — Анализ канала
Темы → рубрикатор → сегменты → Brand Voice Profile → аналитика → база знаний → RAG.

### Этап 5 — AI и генерация
HermesAdapter → LLM adapters → Orchestrator → роли → генератор идей/постов → research → fact-check.

### Этап 6 — Медиа
Image Engine → поиск → генерация → медиатека → лицензии.

### Этап 7 — Редактор и календарь

### Этап 8 — Согласование
Approval Engine → Telegram Bot → уведомления → проверка разрешений → инвалидация.

### Этап 9 — Публикация
Publishing Engine → тестовый канал → идемпотентность → ошибки → production **после проверки**.

### Этап 10 — Аналитика и эксплуатация
Метрики → отчёты → мониторинг → backup → восстановление → обновление → документация.

---

## 5. Docker Compose (шаблон)

См. `docker-compose.yml` в корне проекта.

**Требования §16:**
- health checks — ✅
- restart policies — ✅
- persistent volumes — ✅
- backup scripts — `infra/scripts/`
- **закреплённые версии образов, не `latest`** — ✅

---

## 6. Backup и восстановление

```bash
# infra/scripts/backup.sh
# 1. PostgreSQL
docker exec manu-postgres pg_dump -U manu -Fc manu > data/backups/manu-$(date +%F).dump

# 2. Медиа
tar czf data/backups/media-$(date +%F).tar.gz data/media/

# 3. Hermes (~/.hermes) — отдельно
hermes backup   # согласно документации Hermes

# 4. .env (вне Git, шифрование по необходимости)
```

**Проверка восстановления обязательна** (§21).

---

## 7. Фиксация версий (после установки)

| Компонент | Версия | Дата |
| --- | --- | --- |
| Ubuntu | 24.04 LTS (подтвердить) | — |
| Docker | _заполнить_ | — |
| Docker Compose | _заполнить_ | — |
| PostgreSQL | 16 (закрепить) | — |
| pgvector | _заполнить_ | — |
| Redis | 7 (закрепить) | — |
| **Hermes Agent** | **_заполнить_** | — |
| Python | 3.12+ (backend) | — |
| Node | 22 (frontend) | — |

> Образы **не** используют `latest` в production (§16).

---

## 8. Обновление

```bash
cd /opt/manu-ai
git pull
docker compose build
docker compose up -d
docker compose exec backend alembic upgrade head
# Проверка
docker compose ps
curl -f http://localhost:8000/health

# Hermes — отдельно
hermes update
# сверить /v1/capabilities с HermesAdapter
```

---

## 9. Чек-лист безопасности перед продакшеном

- [ ] Секретов в Git нет (`git log -p | grep -i "api_key"` пусто)
- [ ] `.env` в `.gitignore`
- [ ] `API_SERVER_KEY` задан и не дефолтный
- [ ] Hermes слушает только `127.0.0.1`
- [ ] Caddy требует HTTPS
- [ ] Rate limiting включён
- [ ] PostgreSQL не наружу (только внутренняя сеть)
- [ ] Redis не наружу
- [ ] Docker socket не смонтирован в Hermes
- [ ] `.env` MANU не смонтирован в Hermes
- [ ] Токен публикации отсутствует у Hermes ✅
- [ ] `approvals.unattended_mode: deny`
- [ ] `approvals.deny` настроен
- [ ] Egress allowlist Hermes настроен
- [ ] RBAC работает, только OWNER может одобрять
- [ ] Backup выполняется, восстановление проверено
- [ ] Все тесты §17 проходят

---

## 10. Критерии готовности (§21)

- [ ] Hermes установлен и работает
- [ ] Hermes изолирован от других проектов
- [ ] MANU запускается через Docker Compose
- [ ] Web Dashboard доступен
- [ ] Авторизация работает
- [ ] Telegram-архив импортируется
- [ ] Анализ канала работает
- [ ] Профиль авторского стиля создан
- [ ] База знаний работает, поиск работает
- [ ] B2C и B2B разделены
- [ ] Генерация идей работает
- [ ] Генерация публикаций работает
- [ ] Research работает
- [ ] Fact-check работает
- [ ] Image Engine работает
- [ ] Редактор работает
- [ ] Календарь работает
- [ ] Telegram Bot работает
- [ ] Согласование работает
- [ ] **Публикация работает только после approval**
- [ ] Повторные задачи не создают дубли
- [ ] История действий сохраняется
- [ ] Backup выполняется, восстановление проверено
- [ ] Документация актуальна
- [ ] Критические тесты проходят

---

## 12. Фактическое развёртывание (2026-12-03)

Развёртывание отличается от проектной схемы §3: **TLS и внешний вход делает хостовый
nginx, а не Caddy** (Caddy на сервере не установлен, `/etc/caddy` отсутствует). Это не
меняет архитектуру приложения, но фиксируется здесь, чтобы не искать несуществующий
Caddyfile.

```
Интернет
  │
  ├── manu-stilist.duckdns.org ──► 127.0.0.1:9119  (Hermes chat UI, существующий сервис)
  │
  └── app.manu-stilist.duckdns.org ──► 127.0.0.1:3000  (frontend-контейнер MANU)
                                            │
                                            └── /api/ ──► backend:8000 (внутр. сеть compose)
```

| Что | Значение |
| --- | --- |
| Домен приложения | `app.manu-stilist.duckdns.org` (A → 45.88.67.34 через DuckDNS) |
| Vhost | `/etc/nginx/sites-available/manu-app` → symlink в `sites-enabled` |
| Сертификат | Let's Encrypt, `/etc/letsencrypt/live/app.manu-stilist.duckdns.org/` |
| Продление | `certbot.timer` (systemd), продление тем же nginx-плагином |
| Апекс-домен | не тронут: `manu-stilist.duckdns.org` продолжает вести на Hermes |

Проверка:

```bash
curl -s https://app.manu-stilist.duckdns.org/api/v1/health
curl -sI http://app.manu-stilist.duckdns.org/            # 301 → https
sudo openssl x509 -in /etc/letsencrypt/live/app.manu-stilist.duckdns.org/fullchain.pem \
  -noout -subject -dates
```

**Открытый вопрос безопасности.** Приложение опубликовано с `AUTH_REQUIRED=false` и
`ENVIRONMENT=development` (значения в `/opt/anu-ai/.env`), единственный пользователь —
`admin@example.com` с ролью OWNER. До включения обязательной аутентификации панель
доступна без логина. Перед эксплуатацией: `AUTH_REQUIRED=true`, реальный email владельца
и смена пароля, `ENVIRONMENT=production`.


### Миграция фиксации адресата Telegram (`f42b8d31c7a6`)

- Согласование фиксирует настроенный Telegram-адресат (БД → .env), включая явно заданный тестовый канал.
- Карточка Telegram показывает адресат и сохраняет его; смена адресата до нажатия «Одобрить» и старые карточки без адресата отклоняются. Для получения новой карточки создайте новую версию в Dashboard и повторно отправьте на согласование.
- Отправка блокируется, если адресат не был зафиксирован, либо текущий настроенный адресат отличается. Исторический адресат неизвестен: не подставляйте текущий адресат в старые строки SQL.
- До обновления остановите worker/beat, проверьте резервную копию БД. После миграции старые APPROVED/SCHEDULED посты для новой отправки следует открыть в Dashboard, сохранить/создать новую версию, отправить на согласование и одобрить владельцем заново. Сверьте новый адресат в настройках и в строке публикации. Не переотправляйте уже PUBLISHED или PUBLISHING посты.
- Если канал пока не настроен, согласование возможно, но его адресат остаётся неизвестным; настройка канала позднее требует повторного согласования.
- Для production предпочтителен постоянный числовой chat ID Telegram: @username может быть переименован или передан другому каналу. Сравнение выполняется по настроенному идентификатору, без дополнительного сетевого вызова.

Dashboard отображает текущий адресат на кнопке одобрения и передаёт серверу
ID показанной версии и адресат; устаревшие сведения блокируются. Программные
клиенты API должны также передавать `expected_version_id` и
`expected_telegram_target` в запросе `POST /posts/{id}/approve`.

### Проверка фактов при обновлении

После миграции, добавляющей `post_versions.fact_check_*`, исторические версии
остаются непроверенными. По умолчанию `FACT_CHECK_REQUIRED=true`: перед
следующим одобрением/публикацией выполните ручную проверку каждого актуального
поста в Dashboard. Проверяемый текст и источники привязаны к версии. Не
заполняйте старые PASS автоматически. Отключение требования — явное решение
оператора; известный статус blocked всё равно препятствует отправке.
