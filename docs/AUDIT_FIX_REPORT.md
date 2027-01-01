> Исторический отчёт. Текущий запуск описан в инструкции по развёртыванию и ADR-007.

# AUDIT_FIX_REPORT — выполнение AUDIT_AND_FIX.md (этапы 0–11)

**Дата:** 2026-12-18
**Ветка:** `master`
**Итог тестов:** `370 passed, 26 skipped` (`cd backend && python -m pytest -q`)
**Линтер:** `ruff check .` → `All checks passed!`

Пропущенные 26 тестов требуют приватный архив Telegram Desktop
(`data/import/source/result.json`, 2537 сообщений), которого нет в Git.

---

## Этап 0 — Baseline

**Статус:** PASS

- Ветка `master`, дерево чистое на старте этапа 1.
- Тесты: `sudo .venv/bin/python -m pytest -q` (встраиваемый PostgreSQL 18 + pgvector,
  БД `manu_test` в `/tmp/manu-pgdata`), линтер `ruff check .`.
- Секреты в Git отсутствуют (единственный «токен» — фикстура
  `123456789:***` в `tests/test_settings_telegram_api.py`).

## Этап 1 — Интеграция MANU ↔ старый AI-исполнитель

**Статус:** PASS — коммиты `96f0191`, `0f2c0ee`

- `Httpстарый AI-исполнитель` приведён к реальному контракту старый AI-исполнитель API server:
  `POST /v1/runs` c `{"input", "instructions"}` и `Idempotency-Key` (ответ 202),
  строковый `output` нормализуется, `AdapterAuthError` на 401/403,
  health-статусы `ok` / `unreachable` / `timeout` / `unauthorized` /
  `protocol_error` / `not_configured`, поддержка маршрута `/p/<profile>`.
- Сеть: `docker-compose.yml` — `extra_hosts: host.docker.internal:host-gateway`
  у `backend`/`worker`, `старый AI-исполнитель_BASE_URL=http://host.docker.internal:8642/p/manu`.
  старый AI-исполнитель API server слушает `172.17.0.1:8642` (docker0, не публичный интернет).
  `docker-compose.старый AI-исполнитель.yml`: `API_SERVER_HOST=0.0.0.0` внутри контейнера,
  порт наружу только `172.17.0.1:8642:8642`.
- Живая проверка: `GET /api/v1/старый AI-исполнитель/health` → `{"ok": true, "status": "ok"}`,
  `/api/v1/старый AI-исполнитель/capabilities` → 200.
- Тесты: `tests/test_adapters.py` (контракт, auth/protocol ошибки, префикс),
  `tests/test_старый AI-исполнитель_network_contract.py` (compose/сеть, токен публикации не в
  старый AI-исполнитель-пути), `tests/test_ai_api.py::test_старый AI-исполнитель_health_not_configured`.

## Этап 2 — Единый источник настроек Telegram

**Статус:** PASS — коммит `7850b72`

- `AppSettingsService.publishing()` — единый runtime-источник (БД → `.env`),
  добавлены `enabled` и `ready`.
- Ручная публикация (`routes/publishing.py`), Celery-воркер (`_publish_due_posts`),
  `deps.get_telegram_publisher`, `/settings/public`, `/health/detailed` — через
  один сервис.
- Тесты: `tests/test_publishing_settings_source.py` (7 тестов: канал из БД,
  смена канала, 503 без токена/канала, секрет не в ответах, воркер).

## Этап 3 — `publishing_enabled` в фоновых задачах

**Статус:** PASS — коммит `a8404c3`

- Guard в `PublishingService.publish()` (флаг читается в момент выполнения).
- Воркер при выключенном флаге пропускает очередь: `report["skipped"]`,
  Telegram API не вызывается, пост остаётся `SCHEDULED`, `PublishJob` не создаётся.
- Тесты: `tests/test_publishing_enabled_guard.py` (8 тестов).

## Этап 4 — Диагностические endpoints

**Статус:** PASS — коммит `1300fa2`

- `/api/v1/telegram/status` и `/api/v1/publishing/status` закрыты `require_owner`.
- UI: карточки Telegram/публикации в настройках — только для OWNER.
- Живая проверка: анонимно 401, OWNER 200.
- Тесты: `tests/test_diagnostic_endpoints_auth.py`.

## Этап 5 — Transactional outbox уведомлений

**Статус:** PASS — коммит `14a8852`

- Модель `NotificationOutbox`, миграция `b4e6c2f8d1a3` (применена, `alembic current` = head).
- `PostService.submit()` пишет событие в БД в той же транзакции, что `IN_REVIEW`;
  сетевой вызов из submit удалён.
- `deliver_pending_outbox()` + Celery beat `deliver-notification-outbox` (30 c):
  доставка после commit, `sent` только после ответа Telegram, retry до 5 попыток,
  устаревшие события (`не IN_REVIEW` / версия изменилась) отклоняются.
- Тесты: `tests/test_notification_outbox.py` (8 тестов).

## Этап 6 — Rate limiting

**Статус:** PASS — коммит `8e5a402`

- `app/api/rate_limit.py`: Redis fixed-window 60 c, при недоступном Redis —
  in-process fallback + WARNING (не отключается молча).
- Лимиты: login 10/мин на IP; AI-endpoints 30/мин на пользователя (или IP).
  `X-Forwarded-For` принимается только от доверенных прокси (CIDR).
- Закрыты: `/auth/login`, `/agents/run`, `/analysis/classify-llm`,
  `/analysis/ideas/generate`, `/posts/{id}/rework`, `/knowledge/documents|search`,
  `/media/search|generate`. Ответ 429 + `Retry-After`.
- Живая проверка: 10 неудачных login → 401, 11-й → 429 `retry-after: 60`.
- Тесты: `tests/test_rate_limit.py` (8 тестов).

## Этап 7 — Logout и отзыв токенов

**Статус:** PASS — коммит `e2d82e8`

- JWT получил `jti`; `POST /auth/logout` добавляет `jti` в denylist до `exp`
  (Redis, fallback in-process).
- `deps._resolve_user` отклоняет отозванный токен (401).
- Живая проверка: login → me 200 → logout 204 → me 401 → повторный login 200.
- Тесты: `tests/test_token_revocation.py`.

## Этап 8 — Канонические prompt-файлы

**Статус:** PASS — коммит `5c828b6`

- Канонический источник — `prompts/<role>/system.md`; плоские дубли `prompts/*.md`
  (11 файлов, содержимое сверено) удалены; ссылок в коде/документации нет.
- Тесты: `tests/test_prompts.py` (все 11 ролей, канонический файл, уникальность,
  отсутствие дублей, fallback).

## Этап 9 — Документация Telegram-архива

**Статус:** PASS — коммит `12bd818`

- `docs/TELEGRAM_ARCHIVE.md`: путь, формат, получение (Telegram Desktop / `t.me/s`),
  команда импорта с явным путём, ошибки 400/413, идемпотентность.
- README §3 актуализирован; `.gitignore` исключает `data/import/source/*` (кроме `.gitkeep`).
- Тесты: `tests/test_import_sample_archive.py` + синтетический
  `tests/fixtures/sample_export.json`.

## Этап 10 — CI и GAP-ANALYSIS

**Статус:** PASS — workflow активирован (`4c7e0ca`), прогон
[50288391815](https://github.com/pavelblack63-lgtm/anu-ai/actions/runs/50288391815) на `0dfe1c5`:
backend (ruff + pytest) и frontend (vitest + tsc + vite build) — success.
До этого workflow лежал в `docs/ci-workflow.yml` (OAuth-токен без scope `workflow`);
по ходу активации исправлено: `f3c9892` (убран несовместимый filterwarnings starlette),
`0dfe1c5` (тестовый SECRET_KEY в conftest — в CI нет `.env`).

- Active workflow: `.github/workflows/ci.yml` (копия `docs/ci-workflow.yml`).
  Шаги: backend (Python 3.12, `ruff check`, `pytest` на встраиваемом
  PostgreSQL+pgvector) и frontend (Node 22, `npm ci`, `npm test`, `tsc --noEmit`,
  `vite build`); без секретов и без вызовов Telegram API.
- `docs/GAP-ANALYSIS.md`: исторический снимок помечен как исторический,
  добавлен раздел «Актуализация — 2026-12-18».
- Ruff: все 65 замечаний устранены.

## Этап 11 — Сквозная регрессия

**Статус:** PASS (с оговоркой по C.4)

| Сценарий | Итог |
| --- | --- |
| A. Авторизация | PASS — живая проверка login → me → logout → 401 → login |
| B. Пост и approval | PASS — покрыто тестами outbox/approval (`test_notification_outbox`, `test_posts`, `test_approval_bot`) |
| C. Ручная публикация | PASS — живая публикация одобренного поста `6ffc757e-12c3-4e44-b6ac-9d3ee414f616` через `POST /api/v1/publishing/posts/{id}` (OWNER): job `1de319f2-31da-4c1b-9405-f59a4ce2cceb`, `telegram_message_id=3313`, `https://t.me/manustylist/3313` → 200, пост `PUBLISHED`; остальные 4 APPROVED-поста оставлены владельцу |
| D. Отложенная публикация | PASS — тест «флаг выключен после enqueue»: Telegram не вызывается, пост остаётся `SCHEDULED` |
| E. старый AI-исполнитель | PASS — health ok; статусы `unreachable`/`timeout`/`unauthorized`/`protocol_error`/`not_configured` покрыты тестами |
| F. Rate limiting | PASS — живая проверка login 429; окно восстановления (TTL 60 c); unit-тест `test_window_resets_after_expiry` |

**Живое состояние после этапов:**
- `alembic current` → `b4e6c2f8d1a3 (head)`
- `/api/v1/health` → 200; `/api/v1/старый AI-исполнитель/health` → `{"ok": true, "status": "ok"}`
- `/api/v1/settings/public` → `auth_required: true`, `старый AI-исполнитель_enabled: true`,
  `llm_configured: true`, `telegram_bot_configured: true`, `publishing_configured: true`
- контейнеры: backend healthy, frontend healthy, worker/beat/telegram-bot running
- beat: `publish-due-posts` (60 c) + `deliver-notification-outbox` (30 c)

---

## Дополнительно вне рамок аудита (2026-12-18)

- Frontend unit-тесты: `vitest` + `jsdom` (`npm test`), тесты `lib/utils`, `stores/auth`; шаг в CI.
- §9 GAP: добавлены 6 недостающих страниц — «Контент-план», «Идеи», «Research»,
  «База знаний», «AI Agents», «Модели» (навигация 15 пунктов).
- §6.2 GAP: `content_plan_items` (миграция `d6e9f2a4b7c1`), `/api/v1/content-plan`
  (CRUD) и `/api/v1/content-plan/proportions` (цель/план/факт по рубрикам), тесты.
- Живая публикация: пост `6ffc757e…` → `https://t.me/manustylist/3313` (job `published`).
