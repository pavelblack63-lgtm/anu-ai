# MANU AI

Интеллектуальная платформа управления Telegram-каналом **`@manustylist`** — цифровой редактор fashion-бренда.

> Не «ещё один Telegram AI-бот». Платформа знает историю бренда, понимает аудиторию,
> умеет исследовать fashion-индустрию, создавать профессиональный контент, работать с визуалом,
> планировать публикации и управлять редакционным процессом.
>
> **Никакой публикации без ручного одобрения. Никаких выдуманных фактов. Никакой потери контроля над данными.**

---

## Архитектура

```
Hermes Agent  — интеллектуальное ядро, исполнитель AI-задач (отдельная система, строго изолирована)
MANU AI       — знания бренда, бизнес-логика, UX, редакционный процесс, публикации
```

MANU взаимодействует с Hermes **только** через `HermesAdapter` (HTTP API server).
Hermes **не имеет доступа** к токену публикации, БД MANU и `.env` MANU — гарантировано архитектурно.

Подробнее: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)

---

## Документация

| Документ | Содержание |
| --- | --- |
| [`docs/00-AUDIT.md`](docs/00-AUDIT.md) | Аудит окружения, VPS, Telegram-архива, документации Hermes |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Схемы сервисов и интеграции, структура, модель данных, изоляция, approval |
| [`docs/HERMES_INTEGRATION.md`](docs/HERMES_INTEGRATION.md) | Установка Hermes, конфигурация профиля, HermesAdapter |
| [`docs/TELEGRAM_ARCHIVE.md`](docs/TELEGRAM_ARCHIVE.md) | Telegram-архив: формат, получение, импорт, ошибки |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Аудит VPS, последовательность развёртывания, backup, чек-листы |
| [`docs/SECURITY.md`](docs/SECURITY.md) | Модель безопасности |
| [`docs/adr/`](docs/adr/) | ADR-001…006 — принятые архитектурные решения |
| [`docs/DATABASE.md`](docs/DATABASE.md) | Структура PostgreSQL (22 таблицы, из живой БД) |
| [`docs/API.md`](docs/API.md) | REST API (из OpenAPI) |
| [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) | Руководство пользователя и эксплуатация |
| [Еженедельные розыгрыши](docs/12-WEEKLY-GIVEAWAYS.md) | ТЗ, три варианта, участие через Telegram и подключение |
| [`docs/GAP-ANALYSIS.md`](docs/GAP-ANALYSIS.md) | Сверка MASTER PROMPT v1.0 с реализацией |
| [`AGENTS.md`](AGENTS.md) | Контекст проекта для AI-ассистентов |

---

## Функциональность

- 📊 **Dashboard** — публикации, согласования, задачи AI, статусы сервисов, аналитика
- 🎯 **Контент-стратегия** — рубрики, аудитории, пропорции, сезонные планы (настраиваются в UI)
- 💡 **Генератор идей** — на основе истории канала, стратегии, сезона, трендов
- 🔍 **Research Engine** — источники с FACT / INTERPRETATION / FORECAST / OPINION
- ✍️ **Генератор публикаций** — 11 режимов, несколько вариантов, авторский стиль
- ✅ **Fact Checking** — критические ошибки блокируют согласование
- 🖼️ **Image Engine** — поиск, генерация, медиатека, проверка лицензий
- 📝 **Редактор** — предпросмотр Telegram, версии, сравнение
- 📅 **Контент-календарь** — день/неделя/месяц, фильтры, перенос
- 🔐 **Approval Engine** — согласование только OWNER, hash-верификация
- 🤖 **Telegram Approval Bot** — уведомления и согласование
- 🚀 **Publishing Engine** — идемпотентность, ручная сверка при неопределённом ответе
- 📈 **Аналитика** — метрики публикаций, отчёты

---

## Стек

**Backend:** Python 3.12+, FastAPI, Pydantic, SQLAlchemy 2, Alembic
**БД:** PostgreSQL 16 + pgvector, Redis 7
**Задачи:** Celery + beat
**Frontend:** React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Query, Zustand, TipTap
**Инфра:** Ubuntu 24.04, Docker, Docker Compose, Caddy
**AI:** Hermes Agent + адаптеры LLM (OpenAI, Anthropic, Gemini, OpenRouter, custom)

---

## Начало работы

> ✅ Стек разворачивается через Docker Compose на Ubuntu 24.04 (проверено: 6 сервисов healthy).
> Актуальный статус разделов MASTER PROMPT — [`docs/GAP-ANALYSIS.md`](docs/GAP-ANALYSIS.md).

### 1. Локальная разработка (без VPS)

```bash
# Backend
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload

# Тесты
pytest

# Frontend
cd frontend
npm install
npm run dev
```

### 2. Полное развёртывание (VPS)

См. [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) §4 — поэтапная последовательность.

```bash
cp .env.example .env                      # заполнить секреты
docker compose up -d                      # backend, worker, beat, frontend, postgres, redis
docker compose exec backend alembic upgrade head
docker compose --profile bot up -d        # бот согласования (нужен TELEGRAM_OWNER_USER_ID)
```

### 3. Импорт Telegram-архива

Архив лежит в `data/import/source/result.json` (JSON-экспорт Telegram Desktop,
в Git не хранится — приватные данные). В текущей инсталляции файл получен
скрапингом `t.me/s/manustylist`: `data/import/source/result.tme_scrape.json`
(1377 сообщений, 2020-04 → 2026-12, канал ID `1224099327`).

Команда импорта, формат, получение файла и поведение при ошибках —
[`docs/TELEGRAM_ARCHIVE.md`](docs/TELEGRAM_ARCHIVE.md).

---

## Секреты

Все секреты — **только** в `.env` (в `.gitignore`).

| Секрет | Где хранится |
| --- | --- |
| `DATABASE_URL` | `.env` MANU |
| `TELEGRAM_BOT_TOKEN` (Approval Bot) | `.env` MANU |
| `TELEGRAM_CHANNEL_TOKEN` (публикация) | `.env` MANU — **никогда у Hermes** |
| `API_SERVER_KEY` (Hermes) | `.env` профиля `manu` Hermes |
| `*_API_KEY` (LLM) | `.env` (MANU и/или Hermes) |

**Секретов в Git и в логах быть не должно.**

---

## Тесты

```bash
cd backend && pytest
```

Критические проверки согласования и публикации — см. `AGENTS.md` и MASTER PROMPT §17.
Система **не считается готовой**, пока они не проходят.

---

## Лицензия

MIT (планируется).
