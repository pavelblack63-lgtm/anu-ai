# Этап 2 — MANU Foundation: auth, RBAC и Web Dashboard

Документ описывает реализованный фундамент этапа 2: аутентификацию,
ролевую модель, API Dashboard и фронтенд-каркас. PostgreSQL, backend и
модель данных уже были заложены на этапах 1–6; Docker/Redis остаются
заблокированы (B1/B2), поэтому локальный запуск выполняется без контейнеров.

## 1. Что реализовано

### Backend

| Компонент | Файл | Назначение |
|-----------|------|-----------|
| Пароли и JWT | `app/core/security.py` | argon2id, HS256, fail-closed без секрета |
| Auth-сервис | `app/services/auth.py` | роли, пользователи, аудит |
| Зависимости | `app/api/deps.py` | `get_current_user`, `require_auth`, `require_owner`, `require_editor` |
| API входа | `app/api/routes/auth_routes.py` | `POST /auth/login`, `GET /auth/me`, `POST /auth/logout` |
| Пользователи | `app/api/routes/users.py` | список/создание/карточка (только OWNER) |
| Dashboard | `app/api/routes/dashboard.py` | реальная сводка из БД |
| Публичные настройки | `app/api/routes/settings_routes.py` | флаги без секретов |
| Аудит | `app/api/routes/audit.py`, модель `AuditLog` | журнал действий (OWNER) |
| CLI владельца | `app/scripts/create_owner.py` | идемпотентное создание OWNER |

Роли: `OWNER`, `EDITOR`, `VIEWER`. Только `OWNER` допускается к
пользователям, журналу и — в будущем — к согласованию публикаций (§6.10).

Глобальная защита: бизнес-роутеры подключаются с `Depends(require_auth)`.
При `AUTH_REQUIRED=false` (dev) guard — no-op; при `true` любой запрос без
валидного токена получает 401. `health` и `auth/login` остаются публичными.

### Frontend

`frontend/` — React 18 + TypeScript + Vite + Tailwind + TanStack Query +
Zustand. Компоненты оформлены в стиле shadcn/ui (локальные, без CLI).

| Страница | Что показывает |
|----------|----------------|
| Login | вход по email/паролю, JWT в localStorage |
| Dashboard | сообщения, классификация, медиа, идеи, импорт, состояние систем, рубрики |
| История | фильтры, поиск, пагинация, импорт `result.json` |
| Анализ | отчёт, рубрики, сегменты, Brand Voice, запуск классификации/профиля |
| AI Assistant | задачи через `/agents/run`, честный показ 503 без ключей |
| Медиатека | список, фильтры, ингест, права, usage-check, поиск/генерация (503 без провайдера) |
| Журнал | аудит (только OWNER) |
| Настройки | безопасные флаги, Hermes health, инструкции по `.env` |

Темы: светлая/тёмная (Zustand + `localStorage`). Адаптивная боковая навигация.

## 2. Запуск локально

```bash
# 1. Backend (порт 8000, Hermes занимает 8642)
cd backend
../.venv/bin/python -m alembic upgrade head
ENVIRONMENT=development \
JWT_SECRET='dev-only-secret-0123456789abcdefghij' \
AUTH_REQUIRED=false \
../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 2. Владелец (один раз)
OWNER_EMAIL=owner@manu.local \
OWNER_PASSWORD='ManuDev12345!' \
OWNER_DISPLAY_NAME='Екатерина MANU' \
../.venv/bin/python -m app.scripts.create_owner

# 3. Frontend (Vite проксирует /api на 127.0.0.1:8000)
cd frontend
npm install
npm run dev          # http://127.0.0.1:5173
npm run build        # production-сборка + typecheck
```

Для проверки production-режима аутентификации:

```bash
AUTH_REQUIRED=true JWT_SECRET='...' uvicorn app.main:app --port 8000
```

## 3. Безопасность

* Пароли — argon2id; в API и логах не появляются.
* JWT подписывается секретом из окружения; без секрета выпуск токенов — 503.
* `require_owner` проверяет роль в БД на каждом запросе.
* Аудит фиксирует `login_success`, `login_failed`, `logout`, `user_created`.
  Пароли и токены в аудит не пишутся.
* CORS ограничен `CORS_ORIGINS` (по умолчанию localhost Vite).
* Публичные настройки не содержат секретов и ключей.

## 4. Тестирование

* `tests/test_auth.py` — argon2, JWT (roundtrip, неверный/пустой секрет),
  login/me/logout, аудит, RBAC (OWNER/EDITOR), 401 без токена,
  глобальный guard при `AUTH_REQUIRED=true`, неактивный пользователь.
* `tests/test_dashboard.py` — пустая и заполненная сводка, публичные флаги.
* Frontend: `npm run build` (строгий `tsc --noEmit` + production build).
* Визуальная проверка в браузере: Dashboard, История, Анализ, Медиатека,
  Настройки, Журнал, AI Assistant (честный 503), светлая и тёмная темы;
  console-ошибок нет (кроме ожидаемого 503 от `/agents/run`).

Итог backend: **131 passed**, ruff/format — чисто, `alembic check` — чисто.

## 5. Ограничения

* Docker/Redis/Compose не проверены (B1/B2) — только локальный запуск.
* Telegram Bot для approval (B3) и ID владельца (B4) — Этап 8.
* Публикации и approval — Этап 7/8/9; UI намеренно не содержит кнопок
  публикации, чтобы не было неработающих действий. На Этапе 7 добавлены
  «Публикации» (TipTap, предпросмотр, diff версий) и «Календарь» (drag-and-drop)
  с согласованием OWNER.

## 6. Следующий шаг

Этап 7: модели `posts` / `post_versions` / `approvals` / `publish_jobs`,
неизменяемые версии и `content_hash`, инвалидация approval при изменении
текста/медиа/даты/канала, календарь и редактор.
